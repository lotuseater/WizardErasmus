import json
import os
import re
import sys
import time
from pathlib import Path


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def append_capture(payload: dict) -> None:
    capture_path = os.environ.get("WIZARD_FAKE_AGENT_CAPTURE_PATH")
    if not capture_path:
        return
    path = Path(capture_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload) + "\n")


def load_state() -> dict:
    state_path = os.environ.get("WIZARD_FAKE_AGENT_STATE")
    if not state_path:
        return {}
    path = Path(state_path)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict) -> None:
    state_path = os.environ.get("WIZARD_FAKE_AGENT_STATE")
    if not state_path:
        return
    path = Path(state_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")


def extract_tag(text: str) -> str:
    match = re.search(r"<<([^:<>]+):BEGIN>>", text)
    return match.group(1) if match else ""


def unwrap_protocol(text: str) -> str:
    marker = "Do not use those tokens anywhere else."
    index = text.find(marker)
    if index == -1:
        return text
    return text[index + len(marker):].lstrip()


def maybe_create_requested_file(prompt: str) -> str:
    lower = prompt.lower()
    if "create a file" not in lower and "create a python file" not in lower:
        return ""

    file_match = (
        re.search(r"file called ['\"]([^'\"]+)['\"]", prompt, re.IGNORECASE)
        or re.search(r"file ['\"]([^'\"]+)['\"]", prompt, re.IGNORECASE)
        or re.search(r"file ([A-Za-z0-9_./\\\\-]+)", prompt, re.IGNORECASE)
    )
    if not file_match:
        return ""

    content_match = (
        re.search(r"containing the text ['\"]([^'\"]*)['\"]", prompt, re.IGNORECASE)
        or re.search(r"with the content ['\"]([^'\"]*)['\"]", prompt, re.IGNORECASE)
        or re.search(r"content ['\"]([^'\"]*)['\"]", prompt, re.IGNORECASE)
    )
    content = content_match.group(1) if content_match else "created by fake agent"

    path = Path(file_match.group(1))
    if not path.is_absolute():
        path = Path.cwd() / path
    path.parent.mkdir(parents=True, exist_ok=True)
    last_error: OSError | None = None
    for attempt in range(60):
        temp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}.{attempt}")
        try:
            if path.exists():
                try:
                    if path.read_text(encoding="utf-8") == content:
                        return f"Created {path.name} with requested content."
                except OSError:
                    pass
            temp_path.write_text(content, encoding="utf-8")
            os.replace(temp_path, path)
            return f"Created {path.name} with requested content."
        except OSError as exc:
            last_error = exc
            try:
                if path.exists() and path.read_text(encoding="utf-8") == content:
                    return f"Created {path.name} with requested content."
            except OSError:
                pass
            time.sleep(0.05)
        finally:
            try:
                if temp_path.exists():
                    temp_path.unlink()
            except OSError:
                pass
    if path.exists():
        return f"Created {path.name} with requested content."
    if last_error is not None:
        raise last_error
    path.write_text(content, encoding="utf-8")
    return f"Created {path.name} with requested content."


def extract_erana_advisory(prompt: str) -> str:
    marker = "Optional Erana advisory:"
    index = prompt.find(marker)
    if index == -1:
        return ""
    tail = prompt[index + len(marker):]
    lines: list[str] = []
    for raw_line in tail.splitlines():
        line = raw_line.strip()
        if not line:
            break
        if line.lower().startswith("treat this as optional context"):
            break
        if line.startswith("- "):
            line = line[2:]
        lines.append(line)
    return " ".join(lines).strip()


def erana_behavior(name: str) -> str:
    return os.environ.get(name, "").strip().lower()


def erana_plan_suffix(prompt: str, env_name: str) -> str:
    advice = extract_erana_advisory(prompt)
    behavior = erana_behavior(env_name)
    if not advice or behavior == "ignore" or not behavior:
        return ""
    if behavior == "adopt":
        return f"\n- Applied Erana suggestion: {advice}"
    if behavior == "defer":
        return f"\n- Deferred Erana suggestion for a later verification pass: {advice}"
    return ""


def erana_result_suffix(prompt: str, env_name: str) -> str:
    advice = extract_erana_advisory(prompt)
    behavior = erana_behavior(env_name)
    if not advice or behavior == "ignore" or not behavior:
        return ""
    if behavior == "adopt":
        return f" Applied Erana suggestion: {advice}"
    if behavior == "defer":
        return f" Deferred Erana suggestion for a later verification pass: {advice}"
    return ""


def build_subplan(worker_id: str) -> str:
    return (
        "## Sub-plan\n"
        "### Subworker 1\n"
        f"- Review and format the documentation for {worker_id}'s assignment.\n"
        "### Subworker 2\n"
        f"- Implement the core logic needed to finish {worker_id}'s assignment.\n"
        "### Subworker 3\n"
        f"- Debug test failures and verify integration for {worker_id}'s assignment.\n"
        "Keep the work direct and verifiable.\n"
        "Do not execute the task yet."
    )


def build_response(prompt: str, state: dict) -> str:
    prompt = unwrap_protocol(prompt)
    lower = prompt.lower()
    starts = lower.lstrip()
    created = ""

    if "you are erasmus supervising a live wizard team app run" in starts or "you are fenrus supervising a live wizard team app run" in starts:
        if "current phase: execution" in lower:
            simple_line = re.search(r"^(erasmus|fenrus):", prompt, re.IGNORECASE | re.MULTILINE)
            if simple_line:
                agent_id = simple_line.group(1).lower()
                return f"{agent_id}: CONTINUE"
            if env_flag("WIZARD_FAKE_REVISE_WORKER3_SUBPLAN"):
                return (
                    "worker-1: CONTINUE\n"
                    "worker-2: CONTINUE\n"
                    "worker-3: REVISE | Revise the split so the three subworkers own distinct slices with no overlap before execution begins.\n"
                    "LEADER_NOTE | Require a cleaner worker-3 split before calling the execution healthy."
                )
            if "you are erasmus" in starts:
                return (
                    "worker-1: CONTINUE\n"
                    "worker-2: CONTINUE\n"
                    "worker-3: CONTINUE\n"
                    "LEADER_NOTE | Keep the supervision grounded in the single riskiest assumption."
                )
            return (
                "worker-1: CONTINUE\n"
                "worker-2: CONTINUE\n"
                "worker-3: CONTINUE\n"
                "LEADER_NOTE | Push for a direct artifact check before calling the execution healthy."
            )
        return "LEADER_NOTE | NONE"

    if "handling a user follow-up after the previous team app run already completed" in lower:
        return (
            "REPLY | I noted the completed delivery and will start a concrete follow-up now.\n"
            "FOLLOW_UP | START | Continue the same project and finish the remaining follow-up work."
        )

    if "handling a live follow-up from the user inside team app" in lower:
        followup_match = re.search(r"user follow-up:\s*(.*)$", prompt, re.IGNORECASE | re.DOTALL)
        followup_lower = followup_match.group(1).strip().lower() if followup_match else lower
        if "later" in followup_lower or "after the current plan completes" in followup_lower:
            return (
                "REPLY | I noted the follow-up and will carry it after the current plan completes.\n"
                "FOLLOW_UP | DEFER | Revisit the requested follow-up after the current implementation finishes."
            )
        if "adjust now" in followup_lower or "change the implementation" in followup_lower or "worker-2" in followup_lower:
            return (
                "REPLY | I am adjusting the active implementation now so the team follows the updated requirement.\n"
                "FOLLOW_UP | ADJUST | The user changed the current implementation target.\n"
                "worker-2: REDIRECT | Update the implementation to match the user's follow-up before proceeding.\n"
                "LEADER_NOTE | Re-check the updated requirement while supervising the current run."
            )
        return (
            "REPLY | I reviewed the follow-up and the current implementation can continue unchanged.\n"
            "FOLLOW_UP | NONE"
        )

    if "peer supervision note from" in starts:
        return "Acknowledged the peer supervision note and adjusted the next step accordingly."

    if starts.startswith("you are wizard erasmus, working with fenrus in team app simple mode"):
        return (
            "## Plan\n"
            "- Clarify the concrete target surface and the smallest safe end-to-end path.\n"
            "- Implement the requested result directly instead of delegating it.\n"
            "- Verify the concrete outcome against the task and report residual risk.\n"
            "Keep the work directly executable by one person."
            + erana_plan_suffix(prompt, "WIZARD_FAKE_AGENT_ERANA_ERASMUS_BEHAVIOR")
        )

    if starts.startswith("you are wizard erasmus") and "worker_count" in starts and "worker assignments" in starts:
        return (
            "WORKER_COUNT: 3\n\n"
            "## Plan\n"
            "### Worker 1\n"
            "- Inspect the requested change and prepare the smallest safe edit.\n"
            "### Worker 2\n"
            "- Implement or verify the concrete task output in the target project.\n"
            "### Worker 3\n"
            "- Check integration risk, tests, and any obvious regressions.\n"
            "Proceed directly and report concrete outcomes."
            + erana_plan_suffix(prompt, "WIZARD_FAKE_AGENT_ERANA_ERASMUS_BEHAVIOR")
        )

    if starts.startswith("you are fenrus, reviewing erasmus's team plan"):
        if env_flag("WIZARD_FAKE_AGENT_PLAN_REVISE_ONCE") and not state.get("team_plan_revised_once"):
            state["team_plan_revised_once"] = True
            save_state(state)
            return "The plan needs one tighter adjustment before execution.\nDECISION: REVISE"
        return "The plan is concrete and executable. No revision is required; proceed to worker execution.\nDECISION: EXECUTE"

    if starts.startswith("you are fenrus, reviewing erasmus's simple-mode plan"):
        if env_flag("WIZARD_FAKE_AGENT_PLAN_REVISE_ONCE") and not state.get("simple_plan_revised_once"):
            state["simple_plan_revised_once"] = True
            save_state(state)
            return "The plan needs one tighter adjustment before execution.\nDECISION: REVISE"
        return "The plan is concrete and directly executable by one person. No revision is required; proceed to execution.\nDECISION: EXECUTE"

    if "reviewing worker-" in lower and "sub-plan" in lower and "completed execution result" not in lower:
        if env_flag("WIZARD_FAKE_REVISE_WORKER3_SUBPLAN") and "worker-3" in lower:
            time.sleep(1.0)
        reviewer = "Fenrus" if "you are fenrus" in lower else "Erasmus"
        malformed_reviewer = os.environ.get("WIZARD_FAKE_MALFORMED_SUBPLAN_REVIEWER", "").strip().lower()
        if malformed_reviewer and malformed_reviewer in reviewer.lower():
            return f"{reviewer} review unavailable right now. Please retry this review later."
        return f"{reviewer} review: the sub-plan is concrete enough to execute.\nDECISION: APPROVE"

    if "review the completed result from" in lower and "decision: approve or decision: revise" in lower:
        subject_match = re.search(r"review the completed result from (worker-\d+(?:-subworker-\d+)?)", lower)
        subject_id = subject_match.group(1) if subject_match else ""
        revise_subworker = os.environ.get("WIZARD_FAKE_AGENT_REVISE_SUBWORKER_RESULT_ONCE", "").strip().lower()
        if subject_id and subject_id == revise_subworker and not state.get(f"revised_subworker_result:{subject_id}"):
            state[f"revised_subworker_result:{subject_id}"] = True
            save_state(state)
            return "The completed result is not concrete enough yet and needs one more direct correction.\nDECISION: REVISE"
        return "The completed result is concrete, verified, and ready to accept.\nDECISION: APPROVE"

    if "reviewing worker-" in lower and "completed execution result" in lower:
        subject_match = re.search(r"reviewing (worker-\d+)'s completed execution result", lower)
        subject_id = subject_match.group(1) if subject_match else ""
        revise_worker = os.environ.get("WIZARD_FAKE_AGENT_REVISE_WORKER_RESULT_ONCE", "").strip().lower()
        if subject_id and subject_id == revise_worker and not state.get(f"revised_worker_result:{subject_id}"):
            state[f"revised_worker_result:{subject_id}"] = True
            save_state(state)
            return "The worker result needs one more concrete improvement before acceptance.\nDECISION: REVISE"
        reviewer = "Fenrus" if "you are fenrus" in lower else "Erasmus"
        return f"{reviewer} review: the worker result is concrete enough to accept.\nDECISION: APPROVE"

    if (
        "inside wizard team app. plan your assigned work before execution" in lower
        and ("execution_mode: direct" in lower or "subworker_count:" in lower)
    ):
        worker_match = re.search(r"you are (worker-\d+)", lower)
        worker_id = worker_match.group(1) if worker_match else "worker-1"
        if env_flag("WIZARD_FAKE_REVISE_WORKER3_SUBPLAN") and worker_id == "worker-3":
            time.sleep(1.0)
        return "SUBWORKER_COUNT: 3\n\n" + build_subplan(worker_id) + erana_plan_suffix(prompt, "WIZARD_FAKE_AGENT_ERANA_WORKER_BEHAVIOR")

    if "revise the execution structure" in lower or (
        "revise the delegation plan instead of executing the task" in lower and "subworker 1" in lower
    ):
        worker_match = re.search(r"(worker-\d+)", lower)
        worker_id = worker_match.group(1) if worker_match else "worker-1"
        return "SUBWORKER_COUNT: 3\n\n" + build_subplan(worker_id) + erana_plan_suffix(prompt, "WIZARD_FAKE_AGENT_ERANA_WORKER_BEHAVIOR")

    if "supervising a live wizard team app run" in lower and "-subworker-" in lower:
        subworkers = sorted(set(re.findall(r"(worker-\d+-subworker-\d+):", lower)))
        if not subworkers:
            subworkers = sorted(set(re.findall(r"(worker-\d+-subworker-\d+)", lower)))
        lines = [f"{child}: CONTINUE" for child in subworkers[:3]]
        return "\n".join(lines) if lines else "worker-1-subworker-1: CONTINUE"

    if "you are worker-" in lower and "-subworker-" in lower and "execute your subtask directly" in lower:
        if "oversight regression" in lower:
            time.sleep(3.0)
        created = maybe_create_requested_file(prompt)
        subworker_match = re.search(r"you are (worker-\d+-subworker-\d+)", lower)
        subworker_id = subworker_match.group(1) if subworker_match else "worker-1-subworker-1"
        # Simulate a struggling subworker that produces a poor result on first attempt
        struggle_target = os.environ.get("WIZARD_FAKE_SUBWORKER_STRUGGLE", "").strip().lower()
        if subworker_id == struggle_target and not state.get(f"subworker_struggled:{subworker_id}"):
            state[f"subworker_struggled:{subworker_id}"] = True
            save_state(state)
            return f"{subworker_id} complete. Attempted the task but the result is incomplete and unverified."
        detail = created or f"Completed the concrete slice assigned to {subworker_id}."
        detail += erana_result_suffix(prompt, "WIZARD_FAKE_AGENT_ERANA_SUBWORKER_BEHAVIOR")
        return f"{subworker_id} complete. {detail}"

    if "current result for your worker assignment was not approved" in lower:
        worker_match = re.search(r"you are (worker-\d+)", lower)
        worker_id = worker_match.group(1) if worker_match else "worker-1"
        return (
            f"{worker_id} synthesis complete. Revised the worker result after review, "
            "closed the concrete gap, and re-verified the delivered work."
            + erana_result_suffix(prompt, "WIZARD_FAKE_AGENT_ERANA_WORKER_BEHAVIOR")
        )

    if "synthesize your subworker results into one concise report for erasmus" in lower:
        worker_match = re.search(r"you are (worker-\d+)", lower)
        worker_id = worker_match.group(1) if worker_match else "worker-1"
        return (
            f"{worker_id} synthesis complete. The subworkers finished the assigned slices, "
            "the concrete deliverable is in place, and the remaining risk is low."
            + erana_result_suffix(prompt, "WIZARD_FAKE_AGENT_ERANA_WORKER_BEHAVIOR")
        )

    if "you are worker-1" in lower:
        if "oversight regression" in lower:
            time.sleep(3.0)
        created = maybe_create_requested_file(prompt)
        detail = created or "Reviewed the task, identified the target surface, and prepared the delegation path."
        return f"Worker 1 complete. {detail}"

    if "you are worker-2" in lower:
        if "oversight regression" in lower:
            time.sleep(3.0)
        created = maybe_create_requested_file(prompt)
        detail = created or "Implemented the main requested change in the target project."
        return f"Worker 2 complete. {detail}"

    if "you are worker-3" in lower:
        if "oversight regression" in lower:
            time.sleep(3.0)
        created = maybe_create_requested_file(prompt)
        return "Worker 3 complete. Reviewed integration risk and found no blocking regression in the simulated run."

    if "inside wizard team app simple mode" in lower and "execute the task directly using the agreed plan" in lower:
        created = maybe_create_requested_file(prompt)
        agent_match = re.search(r"you are (erasmus|fenrus)", lower)
        agent_id = agent_match.group(1) if agent_match else "erasmus"
        agent_label = "Erasmus" if agent_id == "erasmus" else "Fenrus"
        detail = created or "Completed the requested task directly, verified the main result, and noted the remaining risk."
        return f"{agent_label} execution complete. {detail}"

    if "revise the final synthesis because validation did not approve it" in lower:
        return (
            "Revised synthesis complete. I removed unsupported claims, addressed the validation feedback, "
            "and kept the summary tied to the worker outputs."
        )

    if "synthesize the worker results" in lower:
        return (
            "Completed the requested workflow with all three workers contributing. "
            "The main task is done, residual risk is low, and the result is ready for user review."
        )

    if "in wizard team app simple mode" in lower and "validate the executor's result" in lower:
        if env_flag("WIZARD_FAKE_AGENT_SIMPLE_VALIDATION_FAIL_ONCE") and not state.get("simple_validation_failed_once"):
            state["simple_validation_failed_once"] = True
            save_state(state)
            return "Validation complete. The executor result still needs improvement before acceptance. VERDICT: FAIL"
        return "Validation complete. I checked the executor result against the task and plan. VERDICT: PASS"

    if "validate the final result" in lower:
        if env_flag("WIZARD_FAKE_AGENT_FINAL_VALIDATION_FAIL_ONCE") and not state.get("final_validation_failed_once"):
            state["final_validation_failed_once"] = True
            save_state(state)
            return "Validation complete. The synthesis still has an unsupported gap. VERDICT: FAIL"
        if env_flag("WIZARD_FAKE_AGENT_FINAL_VALIDATION_FOLLOW_UP_ONCE") and not state.get("final_validation_follow_up_once"):
            state["final_validation_follow_up_once"] = True
            save_state(state)
            follow_up_task = os.environ.get(
                "WIZARD_FAKE_AGENT_FINAL_VALIDATION_FOLLOW_UP_TASK",
                "Continue the same project and finish the remaining follow-up work.",
            ).strip()
            return (
                "Validation complete. The current delivery is acceptable, but a concrete follow-up should continue automatically.\n"
                f"FOLLOW_UP: {follow_up_task}\n"
                "VERDICT: PASS WITH NOTES"
            )
        return "Validation complete. The synthesis matches the worker outputs and the task intent. VERDICT: PASS"

    if "continuing the leaders chat" in lower:
        return "Acknowledged. I can continue the task from here and will keep the response concise."

    if "provide a short oversight note" in lower:
        return "Oversight note: execution is moving, no blocker is visible, and the next step is to finish synthesis."

    if "improve" in lower and "team app" in lower:
        return "Suggested improvement: keep prompts queued per interactive agent session instead of rejecting overlapping work."

    return "Completed the requested step in the simulated agent backend."


def main() -> int:
    prompt = sys.stdin.read()
    state = load_state()
    delay_ms = 0
    try:
        delay_ms = max(0, int(os.environ.get("WIZARD_FAKE_AGENT_DELAY_MS", "0")))
    except ValueError:
        delay_ms = 0
    if delay_ms:
        time.sleep(delay_ms / 1000.0)
    tag = extract_tag(prompt)
    response = build_response(prompt, state)
    append_capture({"prompt": prompt, "response": response, "tag": tag})
    if tag:
        sys.stdout.write(f"<<{tag}:BEGIN>>\n{response}\n<<{tag}:END>>\n")
    else:
        sys.stdout.write(response + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
