import json
import os
import shlex
import shutil
import subprocess
import sys


def tail_excerpt(text: str, limit: int = 240) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[:limit] + "..."


def unavailable(reason: str) -> int:
    detail = reason.strip() or "unknown error"
    sys.stdout.write(f"Gemini unavailable: {detail}\n")
    return 0


def unwrap_protocol(text: str) -> str:
    marker = "Do not use those tokens anywhere else."
    index = text.find(marker)
    if index == -1:
        return text
    return text[index + len(marker):].lstrip()


def extract_response(stdout: str) -> str:
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, dict):
        response = payload.get("response")
        if isinstance(response, str) and response.strip():
            return response.strip()

    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            response = payload.get("response")
            if isinstance(response, str) and response.strip():
                return response.strip()
    return ""


def candidate_cli_paths(program: str) -> list[str]:
    seen: set[str] = set()
    candidates: list[str] = []

    def add(path: str | None) -> None:
        if not path:
            return
        normalized = os.path.normcase(os.path.normpath(path))
        if normalized in seen:
            return
        seen.add(normalized)
        candidates.append(path)

    add(shutil.which(program))
    if os.path.dirname(program):
        add(program if os.path.exists(program) else None)
        return candidates

    appdata = os.environ.get("APPDATA", "").strip()
    local = os.environ.get("LOCALAPPDATA", "").strip()
    for root in filter(None, [appdata, local]):
        add(os.path.join(root, "npm", "gemini.cmd"))
        add(os.path.join(root, "npm", "gemini.exe"))
        add(os.path.join(root, "Microsoft", "WinGet", "Links", "gemini.exe"))
    return [path for path in candidates if os.path.exists(path)]


def extract_tags(text: str) -> tuple[str, str]:
    import re
    match = re.search(
        r"start your answer with\s*(<<[^>]+>>)\s*and end your answer with\s*(<<[^>]+>>)",
        text,
        re.IGNORECASE
    )
    if match:
        return match.group(1), match.group(2)
    return "", ""


def resolve_cli_parts(cli_parts: list[str]) -> list[str]:
    if not cli_parts:
        return ["gemini"]
    program = cli_parts[0]
    resolved_candidates = candidate_cli_paths(program)
    if resolved_candidates:
        for candidate in resolved_candidates:
            if not candidate.lower().endswith(".cmd"):
                continue
            npm_dir = os.path.dirname(candidate)
            js_path = os.path.join(npm_dir, "node_modules", "@google", "gemini-cli", "bundle", "gemini.js")
            if os.path.exists(js_path):
                return [shutil.which("node") or "node", js_path, *cli_parts[1:]]

        cli_path = resolved_candidates[0]
        if cli_path.lower().endswith(".cmd"):
            npm_dir = os.path.dirname(cli_path)
            js_path = os.path.join(npm_dir, "node_modules", "@google", "gemini-cli", "bundle", "gemini.js")
            if os.path.exists(js_path):
                return [shutil.which("node") or "node", js_path, *cli_parts[1:]]
        return [cli_path, *cli_parts[1:]]
    return cli_parts


def main() -> int:
    raw_prompt = sys.stdin.read()
    prompt = raw_prompt.strip()
    if not prompt:
        return unavailable("no prompt was provided")

    cli_command = os.environ.get("WIZARD_TEAM_APP_GEMINI_CLI", "gemini").strip() or "gemini"
    try:
        cli_parts = shlex.split(cli_command, posix=False)
    except ValueError as exc:
        return unavailable(f"invalid Gemini CLI command: {exc}")
    if not cli_parts:
        cli_parts = ["gemini"]
    cli_parts = resolve_cli_parts(cli_parts)

    command = cli_parts + ["-p", "-", "--output-format", "json", "--approval-mode", "plan"]

    model = os.environ.get("WIZARD_TEAM_APP_GEMINI_MODEL", "").strip()
    
    # Simple manual arg parsing to avoid adding dependencies or complex argparse setup
    # in this lightweight headless wrapper.
    args = sys.argv[1:]
    for i, arg in enumerate(args):
        if arg == "--model" and i + 1 < len(args):
            model = args[i + 1]
            break

    if not model:
        model = "flash"

    if model:
        command.extend(["--model", model])

    try:
        timeout_sec = max(1, int(os.environ.get("WIZARD_TEAM_APP_GEMINI_TIMEOUT_SEC", "180")))
    except ValueError:
        timeout_sec = 180

    env = os.environ.copy()
    state_vars = [
        "GEMINI_PROJECT_ROOT",
        "GEMINI_WORKSPACE_DIRS",
        "GEMINI_PLANS_DIR",
        "GEMINI_SESSION_ID",
        "GEMINI_MEMORY_DIR",
        "GEMINI_MODE"
    ]
    for key in state_vars:
        env.pop(key, None)

    try:
        result = subprocess.run(
            command,
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            env=env,
        )
    except FileNotFoundError:
        return unavailable(f"`{cli_parts[0]}` is not installed or not on PATH")
    except subprocess.TimeoutExpired:
        return unavailable("request timed out")
    except OSError as exc:
        return unavailable(str(exc))

    stdout = result.stdout or ""
    stderr = result.stderr or ""
    if result.returncode != 0:
        detail = tail_excerpt(stderr) or tail_excerpt(stdout) or f"exit code {result.returncode}"
        return unavailable(detail)

    response = extract_response(stdout)
    if not response:
        detail = tail_excerpt(stdout) or "empty Gemini CLI response"
        return unavailable(f"unexpected output: {detail}")

    begin, end = extract_tags(raw_prompt)
    final_output = response
    if begin and end:
        if begin not in response:
            final_output = f"{begin}{final_output}"
        if end not in response:
            final_output = f"{final_output}{end}"

    sys.stdout.write(final_output.rstrip() + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
