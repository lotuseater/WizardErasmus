#!/usr/bin/env python3
"""Inspect all running team app instances: agent states, chat, terminals, summary.

Reads the beacon file to discover running instances, then queries each via
the JSON IPC automation layer.

Usage:
  python scripts/inspect_instances.py              # inspect all running instances
  python scripts/inspect_instances.py --pid 26608  # inspect specific PID
  python scripts/inspect_instances.py --json       # output raw JSON instead of formatted text
  python scripts/inspect_instances.py -o report.md # write to file instead of stdout
"""
import argparse
import ctypes
import json
import os
import sys
import tempfile
import time
from pathlib import Path

BEACON_PATH = os.path.join(
    os.environ.get("TEMP") or tempfile.gettempdir(),
    "wizard_team_app",
    "active_instances.json",
)


def process_is_alive(pid) -> bool:
    try:
        value = int(pid)
    except (TypeError, ValueError):
        return False
    if value <= 0:
        return False
    if os.name == "nt":
        access = 0x100000  # SYNCHRONIZE is enough for WaitForSingleObject.
        handle = ctypes.windll.kernel32.OpenProcess(access, False, value)
        if not handle:
            return False
        try:
            return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) == 0x00000102
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(value, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def load_beacon():
    """Load active instances from beacon file."""
    if not os.path.isfile(BEACON_PATH):
        return []
    try:
        with open(BEACON_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"Error reading beacon: {e}", file=sys.stderr)
        return []


def send_command(instance, cmd_dict, timeout=5):
    """Send an automation command and wait for the response (matched by seq)."""
    cmd_path = instance.get("cmd_path", "")
    resp_path = instance.get("resp_path", "")
    if not cmd_path or not resp_path:
        return None

    target_seq = cmd_dict.get("seq", -1)

    # Write command
    try:
        with open(cmd_path, "w", encoding="utf-8") as f:
            json.dump(cmd_dict, f)
    except Exception as e:
        print(f"  Error writing command: {e}", file=sys.stderr)
        return None

    # Poll for response matching our seq
    deadline = time.time() + timeout
    while time.time() < deadline:
        if os.path.isfile(resp_path):
            try:
                with open(resp_path, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                            if obj.get("seq") == target_seq:
                                return obj
                        except json.JSONDecodeError:
                            continue
            except Exception:
                pass
        time.sleep(0.2)

    return None


def get_seq(instance):
    """Get next sequence number for an instance."""
    if not hasattr(get_seq, "_counters"):
        get_seq._counters = {}
    pid = instance.get("pid", 0)
    get_seq._counters[pid] = get_seq._counters.get(pid, 0) + 1
    # Use a time-based base to avoid collision with prior commands across runs.
    return int(time.time() * 1_000_000) + get_seq._counters[pid]


def inspect_instance(instance, include_terminals=True):
    """Gather all data from a single instance. Returns a dict."""
    pid = instance.get("pid", "?")
    result = {
        "pid": pid,
        "session_id": instance.get("session_id", ""),
        "instance_id": instance.get("instance_id", ""),
        "automation_prefix": instance.get("automation_prefix", ""),
    }
    if not process_is_alive(pid):
        result.update({
            "snapshot": None,
            "chat": [],
            "summary_text": "",
            "terminals": {},
            "stale": True,
            "stale_reason": "process_not_running",
            "error": "Stale beacon entry: process is not running",
        })
        return result

    # Preferred fast path: one app-side dump with snapshot + chat + summary + terminals.
    inspect = send_command(instance, {
        "cmd": "inspect",
        "include_chat": True,
        "include_summary": True,
        "include_terminals": include_terminals,
        "seq": get_seq(instance),
    }, timeout=10)
    if inspect and inspect.get("status") == "ok" and isinstance(inspect.get("snapshot"), dict):
        snap = inspect["snapshot"]
        result["snapshot"] = {
            "agent_status": snap.get("agent_status_by_agent", {}),
            "agent_status_reason": snap.get("agent_status_reason_by_agent", {}),
            "approval_state": snap.get("agent_approval_state_by_agent", {}),
            "protocol_state": snap.get("agent_protocol_state_by_agent", {}),
            "waiting_for_server": snap.get("agent_waiting_for_server_by_agent", {}),
            "server_wait_ms": snap.get("agent_server_wait_ms_by_agent", {}),
            "provider": snap.get("active_provider_by_agent", {}),
            "session_backend": snap.get("session_backend_by_agent", {}),
            "phase": snap.get("phase", ""),
            "session_title": snap.get("session_title", ""),
            "task": snap.get("task", ""),
            "project_summary": snap.get("project_summary", ""),
            "run_artifact_dir": snap.get("run_artifact_dir", ""),
            "selected_agent": snap.get("selected_agent", ""),
            "selected_terminal_id": snap.get("selected_terminal_id", ""),
            "token_metrics": snap.get("token_metrics", {}),
            "total_calls": snap.get("token_metrics", {}).get("total_agent_calls", 0),
            "completion_review_states": snap.get("completion_review_states", {}),
            "raw": snap,
        }
        result["chat"] = inspect.get("chat", [])
        result["summary_text"] = inspect.get("summary_text", "")
        terminals = inspect.get("terminals_by_agent", {})
        if include_terminals and isinstance(terminals, dict):
            result["terminals"] = {
                agent_id: text.strip()
                for agent_id, text in terminals.items()
                if isinstance(text, str) and text.strip()
            }
        else:
            result["terminals"] = {}
        return result

    # Fallback for older app builds.
    snap = send_command(instance, {"cmd": "snapshot", "seq": get_seq(instance)})
    if not snap:
        result["snapshot"] = None
        result["chat"] = []
        result["summary_text"] = ""
        result["terminals"] = {}
        result["error"] = "No inspect/snapshot response (instance may not support automation)"
        return result

    token_metrics = snap.get("token_metrics", {})
    result["snapshot"] = {
        "agent_status": snap.get("agent_status_by_agent", {}),
        "agent_status_reason": snap.get("agent_status_reason_by_agent", {}),
        "approval_state": snap.get("agent_approval_state_by_agent", {}),
        "protocol_state": snap.get("agent_protocol_state_by_agent", {}),
        "waiting_for_server": snap.get("agent_waiting_for_server_by_agent", {}),
        "server_wait_ms": snap.get("agent_server_wait_ms_by_agent", {}),
        "provider": snap.get("active_provider_by_agent", {}),
        "session_backend": snap.get("session_backend_by_agent", {}),
        "phase": snap.get("phase", ""),
        "session_title": snap.get("session_title", ""),
        "task": snap.get("task", ""),
        "project_summary": snap.get("project_summary", ""),
        "run_artifact_dir": snap.get("run_artifact_dir", ""),
        "selected_agent": snap.get("selected_agent", ""),
        "selected_terminal_id": snap.get("selected_terminal_id", ""),
        "token_metrics": token_metrics,
        "total_calls": token_metrics.get("total_agent_calls", 0),
        "completion_review_states": snap.get("completion_review_states", {}),
        "raw": snap,
    }

    chat = send_command(instance, {"cmd": "get_chat", "seq": get_seq(instance)})
    result["chat"] = chat.get("lines", []) if chat else []

    summary = send_command(instance, {
        "cmd": "get_control_text",
        "control": "summary",
        "seq": get_seq(instance),
    })
    result["summary_text"] = summary.get("text", "") if summary and summary.get("status") == "ok" else ""

    result["terminals"] = {}
    if include_terminals:
        for agent_id in snap.get("agent_status_by_agent", {}).keys():
            term = send_command(instance, {
                "cmd": "get_terminal_text",
                "agent_id": agent_id,
                "seq": get_seq(instance),
            }, timeout=3)
            if term and "text" in term:
                text = term["text"].strip()
                if text:
                    result["terminals"][agent_id] = text

    return result


def format_report(data, include_terminals=True):
    """Format inspection data as readable markdown text."""
    lines = []
    for inst in data:
        pid = inst.get("pid", "?")
        snap = inst.get("snapshot")
        if not snap:
            lines.append(f"# Instance PID {pid} — NO DATA")
            if inst.get("error"):
                lines.append(f"Error: {inst['error']}")
            lines.append("")
            continue

        title = snap.get("session_title", "(untitled)")
        phase = snap.get("phase", "?")
        calls = snap.get("total_calls", 0)
        metrics = snap.get("token_metrics", {})

        lines.append(f"# Instance PID {pid} — {title}")
        lines.append(
            f"**Phase:** {phase} | **Calls:** {calls} | "
            f"**Interactive Sessions:** {metrics.get('interactive_sessions', 0)} | "
            f"**Fallbacks:** {metrics.get('fallback_count', 0)}"
        )
        lines.append(f"**Session ID:** {inst.get('session_id', '')}")
        lines.append(f"**Run Dir:** {snap.get('run_artifact_dir', '')}")
        if snap.get("task"):
            lines.append("")
            lines.append("## Task")
            lines.append(snap["task"])
        if snap.get("project_summary"):
            lines.append("")
            lines.append("## Project Summary")
            lines.append(snap["project_summary"])
        lines.append("")

        # Agent states table
        lines.append("## Agent States")
        lines.append("| Agent | Status | Reason | Approval | Protocol | Wait ms | Provider | Backend |")
        lines.append("|-------|--------|--------|----------|----------|---------|----------|---------|")
        status = snap.get("agent_status", {})
        reason = snap.get("agent_status_reason", {})
        approval = snap.get("approval_state", {})
        protocol = snap.get("protocol_state", {})
        wait_ms = snap.get("server_wait_ms", {})
        provider = snap.get("provider", {})
        backend = snap.get("session_backend", {})
        for agent_id in sorted(status.keys()):
            s = status.get(agent_id, "?")
            r = reason.get(agent_id, "")
            a = approval.get(agent_id, "?")
            p = protocol.get(agent_id, "?")
            w = wait_ms.get(agent_id, 0)
            prov = provider.get(agent_id, "?")
            back = backend.get(agent_id, "?")
            lines.append(f"| {agent_id} | {s} | {r} | {a} | {p} | {w} | {prov} | {back} |")
        lines.append("")

        # Completion review states
        cr = snap.get("completion_review_states", {})
        if cr:
            lines.append("## Pending Completion Reviews")
            for subj, state in cr.items():
                lines.append(f"- **{subj}**: {json.dumps(state)}")
            lines.append("")

        summary_text = inst.get("summary_text", "")
        if summary_text:
            lines.append("## Summary")
            lines.append("```text")
            lines.append(summary_text)
            lines.append("```")
            lines.append("")

        # Chat
        chat = inst.get("chat", [])
        if chat:
            lines.append("## Chat")
            for msg in chat:
                sender = msg.get("sender", "?")
                text = msg.get("text", "").strip()
                plan = " [plan]" if msg.get("plan_related") else ""
                lines.append(f"**{sender}**{plan}: {text}")
                lines.append("")

        # Terminals
        if include_terminals:
            terminals = inst.get("terminals", {})
            if terminals:
                lines.append("## Terminals")
                for agent_id in sorted(terminals.keys()):
                    text = terminals[agent_id]
                    term_lines = text.splitlines()
                    lines.append(f"### {agent_id} ({len(term_lines)} lines)")
                    lines.append("```")
                    lines.append(text)
                    lines.append("```")
                    lines.append("")

        lines.append("---")
        lines.append("")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Inspect running team app instances")
    parser.add_argument("--pid", type=int, default=0, help="Inspect only this PID")
    parser.add_argument("--json", action="store_true", help="Output raw JSON")
    parser.add_argument("--no-terminals", action="store_true", help="Skip terminal text (faster)")
    parser.add_argument("--include-stale", action="store_true", help="Include stale beacon entries for dead processes")
    parser.add_argument("-o", "--output", type=str, default="", help="Write to file instead of stdout")
    args = parser.parse_args()

    instances = load_beacon()
    if not instances:
        print("No running instances found (beacon file missing or empty).")
        sys.exit(1)

    if args.pid:
        instances = [i for i in instances if i.get("pid") == args.pid]
        if not instances:
            print(f"No instance with PID {args.pid} found.")
            sys.exit(1)

    stale_instances = [i for i in instances if not process_is_alive(i.get("pid"))]
    if not args.include_stale:
        instances = [i for i in instances if process_is_alive(i.get("pid"))]
    if not instances:
        stale_note = f" ({len(stale_instances)} stale beacon entr{'y' if len(stale_instances) == 1 else 'ies'} ignored)" if stale_instances else ""
        print(f"No running instances found{stale_note}.")
        sys.exit(1)

    print(f"Found {len(instances)} running instance(s). Inspecting...", file=sys.stderr)
    if stale_instances and not args.include_stale:
        print(f"Ignored {len(stale_instances)} stale beacon entr{'y' if len(stale_instances) == 1 else 'ies'} for dead process(es).", file=sys.stderr)

    results = []
    for inst in instances:
        pid = inst.get("pid", "?")
        print(f"  Querying PID {pid}...", file=sys.stderr)
        data = inspect_instance(inst, include_terminals=not args.no_terminals)
        results.append(data)

    if args.json:
        output = json.dumps(results, indent=2, ensure_ascii=False)
    else:
        output = format_report(results, include_terminals=not args.no_terminals)

    if args.output:
        output_path = Path(os.path.expandvars(os.path.expanduser(args.output)))
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(output)
        print(f"Report written to {output_path}", file=sys.stderr)
    else:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        print(output)


if __name__ == "__main__":
    main()
