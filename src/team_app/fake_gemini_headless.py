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


def main() -> int:
    prompt = unwrap_protocol(sys.stdin.read())
    payload = {"prompt": prompt}

    try:
        delay_ms = max(0, int(os.environ.get("WIZARD_FAKE_GEMINI_DELAY_MS", "0")))
    except ValueError:
        delay_ms = 0
    if delay_ms:
        time.sleep(delay_ms / 1000.0)

    unavailable_flag = os.environ.get("WIZARD_FAKE_GEMINI_UNAVAILABLE", "").strip().lower()
    if unavailable_flag in {"1", "true", "yes", "on"}:
        response = os.environ.get(
            "WIZARD_FAKE_GEMINI_UNAVAILABLE_MESSAGE",
            "Gemini unavailable: no Gemini Code Assist credentials are available for Erana.",
        )
    else:
        stage_match = re.search(r"Stage label:\s*(.*?)\s*(?:Stage artifact text:|Supporting context:|$)", prompt, re.DOTALL)
        stage = "current stage"
        if stage_match:
            stage = " ".join(stage_match.group(1).split()) or stage
        stage_lower = stage.lower()
        if "warm-up" in stage_lower or "plan" in stage_lower:
            response = (
                f"Erana suggestion: for {stage_lower}, prefer one direct artifact check before broad replanning."
            )
        elif "review" in stage_lower:
            response = (
                f"Erana suggestion: during {stage_lower}, push for one concrete verification pass before approval."
            )
        else:
            response = (
                f"Erana suggestion: keep {stage_lower} narrowly verified and avoid disruptive replanning."
            )

    payload["response"] = response
    append_capture(payload)
    sys.stdout.write(response + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
