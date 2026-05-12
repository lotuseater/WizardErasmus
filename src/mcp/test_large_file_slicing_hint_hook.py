from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


HOOK = Path(__file__).resolve().parent / "large_file_slicing_hint_hook.py"


def _run(event: dict) -> subprocess.CompletedProcess[str]:
    import os
    env = os.environ.copy()
    # The hook now uses hook_output_dedup to suppress identical consecutive
    # emits in production. Tests fire the same content multiple times to
    # verify trigger logic, so disable dedup here to avoid silencing the
    # second-and-later test runs.
    env["WIZARD_HOOK_DEDUP_DISABLE"] = "1"
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(event),
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )


def test_large_file_refactor_prompt_emits_hint(tmp_path: Path) -> None:
    target = tmp_path / "huge.cpp"
    target.write_text("int x;\n" * 1600, encoding="utf-8")

    proc = _run({"prompt": "please split huge.cpp into slices", "cwd": str(tmp_path)})

    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert "large-file-slicing" in payload["additionalContext"]
    assert "slicing_planner.py" in payload["additionalContext"]


def test_small_or_unrelated_prompt_is_quiet(tmp_path: Path) -> None:
    target = tmp_path / "small.py"
    target.write_text("print('ok')\n", encoding="utf-8")

    proc = _run({"prompt": "look at small.py", "cwd": str(tmp_path)})

    assert proc.returncode == 0
    assert proc.stdout == ""


def test_alternate_prompt_event_keys_emit_hint(tmp_path: Path) -> None:
    target = tmp_path / "huge.cpp"
    target.write_text("int x;\n" * 1600, encoding="utf-8")

    proc = _run({"userPrompt": "please refactor huge.cpp", "workingDirectory": str(tmp_path)})

    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert "huge.cpp" in payload["additionalContext"]


def test_malformed_input_fails_open() -> None:
    proc = subprocess.run(
        [sys.executable, str(HOOK)],
        input="not-json",
        text=True,
        capture_output=True,
        check=False,
    )

    assert proc.returncode == 0
    assert proc.stdout == ""
