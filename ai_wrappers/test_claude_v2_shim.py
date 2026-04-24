"""Smoke tests for ai_wrappers/shortcuts/claude_v2.cmd.

Verifies the shim's static contract (references the v2 wrapper, forwards
args, stays inside setlocal) without actually launching the real claude.exe.
Full end-to-end activation is verified during Phase D burn-in in a live
Team App session.
"""
from __future__ import annotations

from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SHIM = REPO_ROOT / "ai_wrappers" / "shortcuts" / "claude_v2.cmd"
V2_WRAPPER = REPO_ROOT / "ai_wrappers" / "claude_cli_wrapper_v2.py"


def test_shim_exists_and_is_nonempty():
    assert SHIM.is_file()
    assert SHIM.stat().st_size > 0


def test_shim_targets_the_v2_wrapper():
    body = SHIM.read_text(encoding="utf-8", errors="replace")
    assert "claude_cli_wrapper_v2.py" in body
    assert "py -3.14" in body


def test_shim_forwards_args():
    body = SHIM.read_text(encoding="utf-8", errors="replace")
    assert "%*" in body, "shim must forward all args via %*"


def test_shim_preserves_exit_code():
    body = SHIM.read_text(encoding="utf-8", errors="replace")
    assert "exit /b %ERRORLEVEL%" in body


def test_shim_uses_setlocal():
    body = SHIM.read_text(encoding="utf-8", errors="replace")
    assert "setlocal" in body, "env changes must not leak back to the caller"


def test_v2_wrapper_target_exists():
    assert V2_WRAPPER.is_file(), "shim points at a wrapper that must exist"
