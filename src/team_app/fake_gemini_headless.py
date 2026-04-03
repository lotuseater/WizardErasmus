import json
import os
import re
import sys
import time
from pathlib import Path


def append_capture(payload: dict) -> None:
    capture_path = os.environ.get("WIZARD_FAKE_GEMINI_CAPTURE_PATH")
    if not capture_path:
        return
    path = Path(capture_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload) + "\n")


def unwrap_protocol(text: str) -> str:
    marker = "Do not use those tokens anywhere else."
    index = text.find(marker)
    if index == -1:
        return text
    return text[index + len(marker):].lstrip()


def extract_tags(text: str) -> tuple[str, str]:
    match = re.search(
        r"start your answer with\s*(<<[^>]+>>)\s*and end your answer with\s*(<<[^>]+>>)",
        text,
        re.IGNORECASE,
    )
    if not match:
        return "", ""
    return match.group(1), match.group(2)


def build_plain_response(prompt: str) -> str:
    stage_match = re.search(
        r"Stage label:\s*(.*?)\s*(?:Stage artifact text:|Supporting context:|$)",
        prompt,
        re.DOTALL,
    )
    stage = "current stage"
    if stage_match:
        stage = " ".join(stage_match.group(1).split()) or stage
    stage_lower = stage.lower()
    if "warm-up" in stage_lower or "plan" in stage_lower:
        return (
            f"Erana suggestion: for {stage_lower}, prefer one direct artifact check before broad replanning."
        )
    if "review" in stage_lower:
        return (
            f"Erana suggestion: during {stage_lower}, push for one concrete verification pass before approval."
        )
    return (
        f"Erana suggestion: keep {stage_lower} narrowly verified and avoid disruptive replanning."
    )


def respond(raw_prompt: str) -> str:
    prompt = unwrap_protocol(raw_prompt)
    payload = {"prompt": prompt}

    try:
        delay_ms = max(0, int(os.environ.get("WIZARD_FAKE_GEMINI_DELAY_MS", "0")))
    except ValueError:
        delay_ms = 0
    if delay_ms:
        time.sleep(delay_ms / 1000.0)

    unavailable_flag = os.environ.get("WIZARD_FAKE_GEMINI_UNAVAILABLE", "").strip().lower()
    if unavailable_flag in {"1", "true", "yes", "on"}:
        plain_response = os.environ.get(
            "WIZARD_FAKE_GEMINI_UNAVAILABLE_MESSAGE",
            "Gemini unavailable: no Gemini Code Assist credentials are available for Erana.",
        )
    else:
        plain_response = build_plain_response(prompt)

    begin, end = extract_tags(raw_prompt)
    response = f"{begin}{plain_response}{end}" if begin and end else plain_response
    payload["response"] = plain_response
    append_capture(payload)
    return response


def main() -> int:
    if sys.stdin.isatty():
        sys.stdout.write("Fake Gemini CLI ready.\n")
        sys.stdout.flush()
        for line in sys.stdin:
            raw_prompt = line.strip()
            if not raw_prompt:
                continue
            sys.stdout.write(respond(raw_prompt) + "\n")
            sys.stdout.flush()
        return 0

    raw_prompt = sys.stdin.read()
    sys.stdout.write(respond(raw_prompt) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
