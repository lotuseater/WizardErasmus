"""Dispatch tests for the Stage-B wrapper copy.

These tests do NOT launch Codex. They verify that ``main()`` normalizes the
wrapper-level ``loop`` modifier and delegates everything else to the
production wrapper.
"""

from __future__ import annotations

import subprocess
import types

import pytest

import ai_wrappers.codex_cli_wrapper_copy as wrapper_copy


def test_loop_argv_dispatches_to_wrapper_loop(monkeypatch):
    captured: dict = {}

    def fake_run_loop(loop_args, *, child_args, env=None, **_kwargs):
        captured["loop_args"] = list(loop_args)
        captured["child_args"] = list(child_args)
        return 0

    def fake_delegate(argv):  # must not be called
        raise AssertionError(f"delegate should not run for loop argv; got {argv!r}")

    monkeypatch.setattr(wrapper_copy, "_run_wrapper_loop", fake_run_loop)
    monkeypatch.setattr(wrapper_copy, "_delegate_to_original", fake_delegate)

    rc = wrapper_copy.main(["loop", "--mode", "dummy", "--max-ticks", "1"])
    assert rc == 0
    assert captured["loop_args"] == ["--mode", "dummy", "--max-ticks", "1"]
    assert captured["child_args"] == []


def test_resume_loop_normalizes_child_and_loop_args(monkeypatch):
    captured: dict = {}

    def fake_run_loop(loop_args, *, child_args, env=None, **_kwargs):
        captured["loop_args"] = list(loop_args)
        captured["child_args"] = list(child_args)
        return 0

    monkeypatch.setattr(wrapper_copy, "_run_wrapper_loop", fake_run_loop)
    rc = wrapper_copy.main(["resume", "loop", "--period", "60"])
    assert rc == 0
    assert captured["loop_args"] == ["--period", "60"]
    assert captured["child_args"] == ["resume"]


def test_non_loop_argv_delegates_to_original(monkeypatch):
    captured: dict = {}

    def fake_delegate(argv):
        captured["argv"] = list(argv)
        return 7

    def fake_run_loop(*args, **kwargs):  # must not be called
        raise AssertionError("loop should not run for non-loop argv")

    monkeypatch.setattr(wrapper_copy, "_delegate_to_original", fake_delegate)
    monkeypatch.setattr(wrapper_copy, "_run_wrapper_loop", fake_run_loop)

    rc = wrapper_copy.main(["exec", "--help"])
    assert rc == 7
    assert captured["argv"] == ["exec", "--help"]


def test_empty_argv_delegates_to_original(monkeypatch):
    calls: list = []

    def fake_delegate(argv):
        calls.append(list(argv))
        return 0

    monkeypatch.setattr(wrapper_copy, "_delegate_to_original", fake_delegate)
    rc = wrapper_copy.main([])
    assert rc == 0
    assert calls == [[]]


def test_delegate_uses_subprocess_against_production_wrapper(monkeypatch):
    """_delegate_to_original should subprocess-run the real wrapper path."""
    captured: dict = {}

    class FakeCompleted:
        returncode = 0

    def fake_run(cmd):
        captured["cmd"] = list(cmd)
        return FakeCompleted()

    monkeypatch.setattr(subprocess, "run", fake_run)
    rc = wrapper_copy._delegate_to_original(["exec", "-h"])
    assert rc == 0
    assert captured["cmd"][1].endswith("codex_cli_wrapper.py")
    assert captured["cmd"][2:] == ["exec", "-h"]
