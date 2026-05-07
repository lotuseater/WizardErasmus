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

    # Priority 1: Check for explicit "review" or "synthesize" tasks which might belong to any agent
    if "synthesize" in lower:
        return "VERDICT: PASS\nThe team has successfully completed the task. Final artifacts verified."
    
    if "validate" in lower:
        return "Validation complete. VERDICT: PASS"

    if (
        "create a file" in lower
        and ("execute" in lower or "executor" in lower or "assigned to you" in lower)
        and "worker count" not in lower
        and "subworker count" not in lower
        and "review" not in lower
    ):
        created = maybe_create_requested_file(prompt)
        return "VERDICT: PASS\nExecution complete. All artifacts generated and verified. " + created

    # Priority 2: Check for specific roles at the START of the prompt
    if starts.startswith("you are fenrus"):
        if "validate the final result" in lower or "validate the final operational result" in lower:
            return "Validation complete. VERDICT: PASS"
        if "review" in lower or "team plan" in lower or "synthesis" in lower:
            # WIZARD_FAKE_FENRUS_PLAN_REVISES exercises the F5 "auto-accept on
            # round 4" path: Fenrus returns DECISION: REVISE for the first N
            # plan reviews and DECISION: EXECUTE thereafter. With N>=3 the
            # controller's auto-accept fall-through must fire on round 4.
            try:
                revise_target = int(
                    os.environ.get("WIZARD_FAKE_FENRUS_PLAN_REVISES", "0"))
            except ValueError:
                revise_target = 0
            already = int(state.get("fenrus_plan_review_count", 0))
            is_plan_review = (
                "decision: execute" in lower and "decision: revise" in lower)
            if revise_target > 0 and is_plan_review and already < revise_target:
                state["fenrus_plan_review_count"] = already + 1
                save_state(state)
                return ("Fenrus review: the plan still needs more concrete "
                        "verification steps. DECISION: REVISE")
            return "Fenrus review: the plan is concrete and executable. DECISION: EXECUTE"
        return "Fenrus online and monitoring the workflow."

    if starts.startswith("you are wizard erasmus"):
        if "agent mode" in lower and "execute the task directly" in lower:
            return "VERDICT: PASS\nExecution complete. Completed the requested step in the simulated agent backend."
        if "review" in lower and "sub-plan" in lower:
            return "Erasmus review: the sub-plan is concrete enough to execute. DECISION: APPROVE"
        if "worker count" in lower or "worker_count" in lower:
            return (
                "WORKER_COUNT: 3\n\n"
                "## Plan\n"
                "### Worker 1\n"
                "CONTEXT_AREA: src/team_app planning and prompt construction paths for the requested change.\n"
                "DO_NOT_INSPECT: build artifacts, data/runtime, unrelated application modules.\n"
                "FIRST_READS: rg for the requested Team App symbols, then the smallest matching source/test files.\n"
                "TOOL_HINTS: use rg for symbol lookup and focused unit tests for verification.\n"
                "TOKEN_TIP: read only the lines around matched symbols before editing.\n"
                "VERIFICATION: report the focused test or fake backend artifact that proves this lane.\n"
                "- Inspect the requested change and prepare the smallest safe edit.\n"
                "### Worker 2\n"
                "CONTEXT_AREA: target project files explicitly named by the task and the worker assignment.\n"
                "DO_NOT_INSPECT: unrelated repo areas and generated output directories.\n"
                "FIRST_READS: assigned file paths or none when the task gives an exact command/output.\n"
                "TOOL_HINTS: use shell/file APIs and direct artifact checks.\n"
                "TOKEN_TIP: preserve the exact assignment instead of reopening broad discovery.\n"
                "VERIFICATION: confirm the concrete output requested by the task.\n"
                "- Implement or verify the concrete task output in the target project.\n"
                "### Worker 3\n"
                "CONTEXT_AREA: focused verification files, tests, and run-log evidence for this task.\n"
                "DO_NOT_INSPECT: full repository sweeps, dependency folders, and generated caches.\n"
                "FIRST_READS: focused tests named by Worker 1 or the task; no broad reads.\n"
                "TOOL_HINTS: run the smallest relevant test lane and inspect bounded output.\n"
                "TOKEN_TIP: summarize only failing or directly relevant lines.\n"
                "VERIFICATION: provide the final focused test result and residual risk.\n"
                "- Check integration risk, tests, and any obvious regressions.\n"
                "Proceed directly and report concrete outcomes."
            )
        return "Erasmus online and leading the team."

    # Priority 3: Worker roles
    if "you are worker" in lower:
        if "subworker count" in lower or "subworker_count" in lower:
            worker_match = re.search(r"you are worker\s*(\d+)", lower)
            worker_id = "worker-" + worker_match.group(1) if worker_match else "worker-1"
            return "SUBWORKER_COUNT: 3\n\n" + build_subplan(worker_id)
        if "execute" in lower or "assigned to you" in lower or "assigned you the following task" in lower:
            created = maybe_create_requested_file(prompt)
            return "VERDICT: PASS\nExecution complete. All artifacts generated and verified. " + created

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
