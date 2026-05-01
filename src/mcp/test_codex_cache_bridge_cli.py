from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


_HERE = Path(__file__).resolve().parent
_CLI = _HERE / "hooks" / "codex_cache_bridge_cli.py"


def _run_cli(action: str, payload: dict, *, cache_dir: Path) -> dict:
    env = {
        **dict(os_environ()),
        "WIZARD_TOOL_CACHE_DIR": str(cache_dir),
        "WIZARD_AGENT": "codex",
    }
    proc = subprocess.run(
        [sys.executable, str(_CLI), action],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        cwd=str(_HERE),
        env=env,
        check=False,
        timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def os_environ() -> dict[str, str]:
    import os

    return dict(os.environ)


def _codex_shell_event(command: str) -> dict:
    return {
        "tool_name": "shell_command",
        "arguments": json.dumps({"command": command}),
    }


def test_cli_post_then_pre_hits(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    target = tmp_path / "target.txt"
    target.write_text("original\n" + ("x" * 200), encoding="utf-8")
    event = _codex_shell_event(f"Get-Content -Path {target}")
    output = "cached output\n" + ("y" * 120)

    stored = _run_cli(
        "post",
        {"event": event, "output": output, "success": True},
        cache_dir=cache_dir,
    )
    assert stored == {"stored": True}

    hit = _run_cli("pre", {"event": event}, cache_dir=cache_dir)

    assert hit["hit"] is True
    assert hit["text"] == output
    assert hit["sourceAgent"] == "codex"


def test_cli_failed_post_does_not_hit(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    target = tmp_path / "target.txt"
    target.write_text("original\n" + ("x" * 200), encoding="utf-8")
    event = _codex_shell_event(f"Get-Content -Path {target}")

    stored = _run_cli(
        "post",
        {"event": event, "output": "error output" * 20, "success": False},
        cache_dir=cache_dir,
    )
    hit = _run_cli("pre", {"event": event}, cache_dir=cache_dir)

    assert stored == {"stored": False}
    assert hit == {"hit": False}


def test_cli_mcp_events_are_not_cached_for_rust_codex(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    event = {
        "tool_name": "mcp__wizard__project_detect",
        "tool_input": {"project_path": str(tmp_path)},
    }

    stored = _run_cli(
        "post",
        {"event": event, "output": "project detect payload " * 20, "success": True},
        cache_dir=cache_dir,
    )
    hit = _run_cli("pre", {"event": event}, cache_dir=cache_dir)

    assert stored == {"stored": False}
    assert hit == {"hit": False}
