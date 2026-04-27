"""
Real-backend task testing for Team App evaluation.

Launches the team app with real Claude Code or Codex backends and runs
programming tasks of varying complexity in Simple and Full modes.
Results are logged to a JSONL file for the evaluation report.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

# Reuse test infrastructure
from test_team_app_mac import (
    APP_EXE,
    kill_app_mac,
    launch_app_mac,
)
from team_app_ui_scenarios import (
    approve_trust_if_prompted,
    set_team_mode,
)
from team_app_ui_test_support import (
    AutomationClient,
    POLL_INTERVAL,
    ROOT,
    artifact_dir_for,
    clean_auto_files,
    make_automation_prefix,
    output_dir_for,
    run_artifact_dir_for,
    shared_run_artifact_root,
)


# Extended timeouts for real backends (LLM calls take 30-120s each)
REAL_PIPELINE_TIMEOUT = 600.0  # 10 minutes per phase
REAL_TOTAL_TIMEOUT = 1800.0    # 30 minutes total for full mode

RESULTS_DIR = ROOT / "docs" / "eval_results"


def _require_ok(response: dict, context: str) -> None:
    if response.get("status") != "ok":
        raise AssertionError(f"{context} failed: {response}")


def configure_real_claude_code(client: AutomationClient, *, team_mode: str = "simple") -> None:
    """Configure app to use real Claude Code as launcher."""
    set_team_mode(client, team_mode)
    _require_ok(client.ui_select_combo("launcher", 0), "select Claude Code launcher")
    _require_ok(client.ui_set_check("danger", True), "enable dangerous mode for autonomy")


def configure_real_codex(client: AutomationClient, *, team_mode: str = "simple") -> None:
    """Configure app to use real Codex as launcher."""
    set_team_mode(client, team_mode)
    _require_ok(client.ui_select_combo("launcher", 1), "select Codex launcher")
    _require_ok(client.ui_set_check("danger", True), "enable dangerous mode for autonomy")


def wait_for_phase(client: AutomationClient, phase: str, timeout: float) -> dict:
    """Wait for the app to reach a specific phase."""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            last = client.snapshot()
        except TimeoutError:
            time.sleep(POLL_INTERVAL)
            continue
        if last.get("phase") == phase:
            return last
        time.sleep(1.0)  # Check less frequently for real backends
    raise TimeoutError(f"phase never reached {phase}: last={last}")


def wait_for_completion(client: AutomationClient, timeout: float) -> dict:
    """Wait for the run to complete (phase=complete or validation done)."""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            last = client.snapshot()
        except TimeoutError:
            time.sleep(1.0)
            continue
        phase = last.get("phase", "")
        if phase == "complete":
            return last
        # Also check if validation/synthesis phase with verdict
        time.sleep(2.0)
    raise TimeoutError(f"run never completed: last={last}")


def collect_run_data(client: AutomationClient) -> dict:
    """Collect all observable data about the completed run."""
    snapshot = client.snapshot()
    chat = client.get_chat()
    summary = client.control_text("summary")

    # Collect terminal text for all agents
    terminals = {}
    for agent_id in ["erasmus", "fenrus", "worker-1", "worker-2", "worker-3"]:
        try:
            text = client.terminal_text(agent_id, timeout=3.0)
            if text.strip():
                terminals[agent_id] = text
        except Exception:
            pass

    return {
        "snapshot": snapshot,
        "chat": chat,
        "summary": summary,
        "terminals": terminals,
    }


def analyze_chat(chat: list[dict]) -> dict:
    """Analyze chat for key workflow events."""
    events = {
        "plan_created": False,
        "fenrus_reviewed": False,
        "revision_requested": False,
        "revision_count": 0,
        "workers_launched": False,
        "execution_started": False,
        "validation_done": False,
        "verdict": None,
        "follow_up": None,
        "errors": [],
    }

    for line in chat:
        text = line.get("text", "")
        sender = line.get("sender", "")
        if "creating the initial plan" in text.lower():
            events["plan_created"] = True
        if "fenrus" in sender.lower() and "review" in text.lower():
            events["fenrus_reviewed"] = True
        if "revise" in text.lower() and "decision" in text.lower():
            events["revision_requested"] = True
            events["revision_count"] += 1
        if "worker" in text.lower() and "launch" in text.lower():
            events["workers_launched"] = True
        if "execution" in text.lower() or "executing" in text.lower():
            events["execution_started"] = True
        if "verdict" in text.lower():
            events["validation_done"] = True
            if "pass" in text.lower():
                events["verdict"] = "PASS"
            elif "fail" in text.lower():
                events["verdict"] = "FAIL"
        if "error" in sender.lower() or "error" in text.lower():
            events["errors"].append(text[:200])

    return events


def run_task(
    task_id: str,
    prompt: str,
    team_mode: str,
    launcher: str = "claude_code",
    timeout: float = REAL_TOTAL_TIMEOUT,
) -> dict:
    """Run a single task and collect results."""
    prefix = make_automation_prefix(f"eval_{task_id}")
    result = {
        "task_id": task_id,
        "prompt": prompt,
        "team_mode": team_mode,
        "launcher": launcher,
        "start_time": time.time(),
        "end_time": None,
        "duration_s": None,
        "status": "unknown",
        "phase_reached": None,
        "chat_analysis": None,
        "summary_excerpt": None,
        "error": None,
    }

    proc = None
    try:
        print(f"\n{'='*70}")
        print(f"[{task_id}] Starting: {team_mode} mode, {launcher} launcher")
        print(f"[{task_id}] Prompt: {prompt[:100]}...")
        print(f"{'='*70}\n")

        proc = launch_app_mac(automation_prefix=prefix)
        client = AutomationClient(prefix)

        # Configure launcher
        if launcher == "codex":
            configure_real_codex(client, team_mode=team_mode)
        else:
            configure_real_claude_code(client, team_mode=team_mode)

        # Submit the task
        _require_ok(client.ui_set_text("prompt", prompt), "set task prompt")
        _require_ok(client.ui_click("go"), "click Go")

        # Wait for the run to leave idle, handling trust prompts
        deadline_idle = time.time() + 120.0
        while time.time() < deadline_idle:
            try:
                snap = client.snapshot()
            except TimeoutError:
                time.sleep(1.0)
                continue
            # Handle trust prompts
            if snap.get("trust_status") == "prompt_required" and snap.get("pending_trust_project"):
                try:
                    resp = client.answer_trust_prompt(True)
                    print(f"  [{task_id}] Approved trust prompt: {resp.get('trust_status', '?')}")
                    time.sleep(2.0)
                except Exception as e:
                    print(f"  [{task_id}] Trust approval failed: {e}")
            if snap.get("phase") != "idle":
                break
            time.sleep(1.0)

        # Poll progress and log updates
        start = time.time()
        last_phase = "idle"
        last_agents = 0
        last_log_time = 0
        while time.time() - start < timeout:
            try:
                snap = client.snapshot(timeout=15.0)
            except TimeoutError:
                print(f"  [{task_id}] {time.time() - start:.0f}s - snapshot timeout (app may be busy)")
                time.sleep(5.0)
                continue

            phase = snap.get("phase", "unknown")
            agents = snap.get("agents", 0)
            pending = snap.get("pending_resumes", 0)
            now = time.time()

            if phase != last_phase or agents != last_agents or now - last_log_time > 30:
                elapsed = now - start
                print(f"  [{task_id}] {elapsed:.0f}s - phase={phase}, agents={agents}, "
                      f"pending_resumes={pending}, trust={snap.get('trust_status', '?')}")
                last_phase = phase
                last_agents = agents
                last_log_time = now

            if phase == "complete":
                break

            # Continuously handle trust prompts mid-run
            if snap.get("trust_status") == "prompt_required" and snap.get("pending_trust_project"):
                try:
                    resp = client.answer_trust_prompt(True)
                    print(f"  [{task_id}] Approved mid-run trust prompt: {resp.get('trust_status', '?')}")
                    time.sleep(2.0)
                except Exception:
                    pass

            time.sleep(5.0)

        # Collect final data
        data = collect_run_data(client)
        result["end_time"] = time.time()
        result["duration_s"] = result["end_time"] - result["start_time"]
        result["phase_reached"] = data["snapshot"].get("phase", "unknown")
        result["status"] = "completed" if result["phase_reached"] == "complete" else "incomplete"
        result["chat_analysis"] = analyze_chat(data["chat"])
        result["summary_excerpt"] = data["summary"][:2000] if data["summary"] else None
        result["agent_count"] = data["snapshot"].get("agents", 0)
        result["terminal_agents"] = list(data["terminals"].keys())

        # Save full run data
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        full_data_path = RESULTS_DIR / f"{task_id}_full.json"
        full_data_path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")

        print(f"\n[{task_id}] Result: {result['status']} in {result['duration_s']:.0f}s")
        print(f"[{task_id}] Phase: {result['phase_reached']}, Agents: {result.get('agent_count', '?')}")
        if result["chat_analysis"]:
            ca = result["chat_analysis"]
            print(f"[{task_id}] Verdict: {ca.get('verdict', 'N/A')}, "
                  f"Revisions: {ca.get('revision_count', 0)}, "
                  f"Errors: {len(ca.get('errors', []))}")

    except Exception as e:
        result["end_time"] = time.time()
        result["duration_s"] = result["end_time"] - result["start_time"]
        result["status"] = "error"
        result["error"] = str(e)
        print(f"\n[{task_id}] ERROR: {e}")

    finally:
        if proc:
            kill_app_mac(proc)
        clean_auto_files(prefix)

    return result


# ── Task Definitions ──────────────────────────────────────────────────

PROJECT_ROOT = str(ROOT)

SIMPLE_TASKS = {
    # Memo §17 acceptance smoke pair (TEAM_APP_MEMO.md). HI verifies the GUI
    # survives a tiny prompt; MWFW verifies the full plan->review->execute
    # chain produces three distinct artifact files. These run on real
    # launchers and so are subject to quota — main() will swap in a fallback
    # launcher when the configured one is rate-limited.
    "HI": "Hi",
    "MWFW": (
        "Three workers. Each worker writes one file, with these names and "
        "contents:\n"
        "  - Worker 1: write 'worker_1_output.txt' containing exactly the "
        "single line 'Worker 1 done'.\n"
        "  - Worker 2: write 'worker_2_output.txt' containing exactly the "
        "single line 'Worker 2 done'.\n"
        "  - Worker 3: write 'worker_3_output.txt' containing exactly the "
        "single line 'Worker 3 done'.\n"
        "All three files must end up in the project working directory. "
        "After the workers finish, Erasmus synthesizes a one-line summary "
        "naming the three files; Fenrus reviews the synthesis."
    ),
    "S1": (
        f"In the file {PROJECT_ROOT}/src/team_app/team_types.h, the toUtf8() function "
        "replaces non-ASCII chars with '?'. Change it to use the UTF-8 encoding of "
        "U+FFFD (replacement character) instead, and add a brief inline comment "
        "explaining why. Do not change anything else."
    ),
    "S2": (
        f"In the project at {PROJECT_ROOT}, add a new helper function "
        "'bool isAnyWorkerId(std::string_view id)' to "
        "src/team_app/team_types.h that returns true for primary workers (worker-1 etc), "
        "subworkers (worker-1-subworker-1 etc), or any ID starting with 'worker-'. "
        "Add corresponding test cases in a new or existing test file under tests/unit/."
    ),
    "S3": (
        f"In the project at {PROJECT_ROOT}, "
        "the displayNameForAgentIdUtf8 function in src/team_app/team_types.h and the "
        "displayNameUtf8 function in src/team_app/team_prompt_builder.cpp duplicate the "
        "same name-mapping logic. Refactor to eliminate the duplication: make "
        "team_prompt_builder.cpp call displayNameForAgentIdUtf8 from team_types.h "
        "instead of its local copy. Verify the public API remains stable."
    ),
    "S4": (
        f"In the project at {PROJECT_ROOT}, "
        "the extractIndexedSection() function in src/team_app/team_types.h has a subtle "
        "issue: if the plan text contains 'Worker 10' and we search for 'Worker 1', "
        "the substring match finds 'Worker 10' first. Diagnose the exact failure "
        "scenario, write a failing test case in tests/unit/, then fix the function "
        "so it only matches complete section headings."
    ),
}

FULL_TASKS = {
    "F1": (
        f"In the project at {PROJECT_ROOT}, "
        "add a --team-mode command-line argument to the team app that lets users specify "
        "Simple or Full mode from the command line, bypassing the UI combo box. "
        "Support --team-mode=simple and --team-mode=full. Wire it through the argument "
        "parsing in src/team_app_mac/main.mm (macOS), apply it at startup in "
        "src/team_app_mac/app_window_mac.mm, and add unit tests in tests/unit/."
    ),
    "F2": (
        f"In the project at {PROJECT_ROOT}, "
        "implement a task history feature: the team app should save completed tasks to "
        "a JSON file (~/.wizard_team_app_history.json) with task text, mode (simple/full), "
        "duration in seconds, agent count, and outcome (pass/fail/incomplete). "
        "Add a method to load the last 5 tasks on startup. Include persistence logic, "
        "serialization/deserialization, and unit tests."
    ),
    "F3": (
        f"In the project at {PROJECT_ROOT}, "
        "extract the completion review logic from "
        "src/team_app/team_workflow_controller.cpp into a new CompletionReviewManager "
        "class with its own header and source files. Move startCompletionReview, "
        "recordCompletionReview, ensureCompletionReviewActive, "
        "completionReviewReachedLimit, and all related state (completion_review_states "
        "map) into the new class. Update all callers in team_workflow_controller.cpp."
    ),
    "F4": (
        f"In the project at {PROJECT_ROOT}, "
        "improve the team app's error handling. Review the codebase and make it "
        "more robust against common failure modes."
    ),
}


CAPACITY_FAILURE_MARKERS = (
    "rate limit",
    "rate-limit",
    "quota exceeded",
    "usage limit",
    "out of credits",
    "out of tokens",
    "insufficient quota",
    "429",
    "throttled",
    "capacity",
    "anthropic api error",
)

LAUNCHER_FALLBACK_CHAIN = ["claude_code", "codex"]


def _looks_like_capacity_failure(result: dict) -> bool:
    """Inspect collected run data for provider capacity / quota signals so
    we can swap launchers instead of treating an exhausted account as a
    real workflow regression."""
    haystack = []
    chat_analysis = result.get("chat_analysis") or {}
    haystack.append(json.dumps(chat_analysis, default=str))
    if result.get("summary_excerpt"):
        haystack.append(str(result["summary_excerpt"]))
    if result.get("error"):
        haystack.append(str(result["error"]))
    text = "\n".join(haystack).lower()
    return any(marker in text for marker in CAPACITY_FAILURE_MARKERS)


def _next_fallback_launcher(current: str, used: set[str]) -> str | None:
    """Return the next launcher to try after `current` ran out of quota,
    skipping any launcher already attempted in the current task lane."""
    for candidate in LAUNCHER_FALLBACK_CHAIN:
        if candidate == current or candidate in used:
            continue
        return candidate
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Real-backend Team App task evaluation")
    parser.add_argument("--tasks", nargs="+",
                        help="Specific task IDs to run (e.g., S1 S2 F1)")
    parser.add_argument("--launcher", choices=["claude_code", "codex", "auto"], default="claude_code",
                        help="Launcher backend to use; 'auto' walks LAUNCHER_FALLBACK_CHAIN until quota allows")
    parser.add_argument("--timeout", type=float, default=REAL_TOTAL_TIMEOUT,
                        help="Total timeout per task in seconds")
    args = parser.parse_args()

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    all_tasks = {}
    for tid, prompt in SIMPLE_TASKS.items():
        all_tasks[tid] = ("simple", prompt)
    for tid, prompt in FULL_TASKS.items():
        all_tasks[tid] = ("full", prompt)

    tasks_to_run = args.tasks or list(all_tasks.keys())
    results = []

    for tid in tasks_to_run:
        if tid not in all_tasks:
            print(f"Unknown task: {tid}, skipping")
            continue
        mode, prompt = all_tasks[tid]
        # Iterate the launcher fallback chain. With --launcher auto we begin
        # at the head of the chain; with an explicit launcher we still fall
        # through to the next when the first one trips a quota / rate-limit
        # signal so a single rate-limited account does not red the whole
        # evaluation run.
        used: set[str] = set()
        launcher = LAUNCHER_FALLBACK_CHAIN[0] if args.launcher == "auto" else args.launcher
        while True:
            used.add(launcher)
            result = run_task(
                task_id=tid,
                prompt=prompt,
                team_mode=mode,
                launcher=launcher,
                timeout=args.timeout,
            )
            if not _looks_like_capacity_failure(result):
                break
            fallback = _next_fallback_launcher(launcher, used)
            if not fallback:
                print(f"  [{tid}] capacity failure on {launcher} and no fallback launcher available")
                break
            print(f"  [{tid}] capacity failure on {launcher}; switching to {fallback}")
            launcher = fallback
        results.append(result)

        # Save incremental results
        results_path = RESULTS_DIR / f"eval_results_{args.launcher}.jsonl"
        with open(results_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(result, default=str) + "\n")

    # Print summary
    print(f"\n{'='*70}")
    print("EVALUATION SUMMARY")
    print(f"{'='*70}")
    for r in results:
        status = r["status"]
        duration = r.get("duration_s", 0)
        verdict = r.get("chat_analysis", {}).get("verdict", "N/A") if r.get("chat_analysis") else "N/A"
        print(f"  {r['task_id']:4s} | {r['team_mode']:6s} | {status:12s} | {duration:6.0f}s | verdict={verdict}")
    print(f"{'='*70}")

    return 0 if all(r["status"] in ("completed",) for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
