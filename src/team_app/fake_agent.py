import os
import re
import sys
import time
from pathlib import Path


def extract_tag(text: str) -> str:
    match = re.search(r"<<([^:<>]+):BEGIN>>", text)
    return match.group(1) if match else ""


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
    path.write_text(content, encoding="utf-8")
    return f"Created {path.name} with requested content."


def build_response(prompt: str) -> str:
    lower = prompt.lower()
    created = maybe_create_requested_file(prompt)

    if "you are wizard erasmus" in lower and "exactly three non-overlapping worker assignments" in lower:
        return (
            "## Plan\n"
            "### Worker 1\n"
            "- Inspect the requested change and prepare the smallest safe edit.\n"
            "### Worker 2\n"
            "- Implement or verify the concrete task output in the target project.\n"
            "### Worker 3\n"
            "- Check integration risk, tests, and any obvious regressions.\n"
            "Proceed directly and report concrete outcomes."
        )

    if "you are fenrus, reviewing erasmus's team plan" in lower:
        return "The plan is concrete and executable. No revision is required; proceed to worker execution.\nDECISION: EXECUTE"

    if "peer supervision note from" in lower:
        return "Acknowledged the peer supervision note and adjusted the next step accordingly."

    if "you are erasmus supervising a live wizard team app run" in lower or "you are fenrus supervising a live wizard team app run" in lower:
        if "current phase: execution" in lower:
            if "you are erasmus" in lower:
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

    if "you are worker-1" in lower:
        if "oversight regression" in lower:
            time.sleep(3.0)
        detail = created or "Reviewed the task, identified the target surface, and prepared the edit path."
        return f"Worker 1 complete. {detail}"

    if "you are worker-2" in lower:
        if "oversight regression" in lower:
            time.sleep(3.0)
        detail = created or "Implemented the main requested change in the target project."
        return f"Worker 2 complete. {detail}"

    if "you are worker-3" in lower:
        if "oversight regression" in lower:
            time.sleep(3.0)
        return "Worker 3 complete. Reviewed integration risk and found no blocking regression in the simulated run."

    if "synthesize the worker results" in lower:
        return (
            "Completed the requested workflow with all three workers contributing. "
            "The main task is done, residual risk is low, and the result is ready for user review."
        )

    if "validate the final result" in lower:
        return "Validation complete. The synthesis matches the worker outputs and the task intent. VERDICT: PASS"

    if "continuing the leaders chat" in lower:
        return "Acknowledged. I can continue the task from here and will keep the response concise."

    if "provide a short oversight note" in lower:
        return "Oversight note: execution is moving, no blocker is visible, and the next step is to finish synthesis."

    if "improve" in lower and "team app" in lower:
        return "Suggested improvement: keep prompts queued per interactive agent session instead of rejecting overlapping work."

    return created or "Completed the requested step in the simulated agent backend."


def main() -> int:
    prompt = sys.stdin.read()
    tag = extract_tag(prompt)
    response = build_response(prompt)
    if tag:
        sys.stdout.write(f"<<{tag}:BEGIN>>\n{response}\n<<{tag}:END>>\n")
    else:
        sys.stdout.write(response + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
