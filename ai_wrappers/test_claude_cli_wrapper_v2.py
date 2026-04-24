"""V2 wrapper routing behavior under the ``WIZARD_CLAUDE_ROUTE_V2`` gate.

With the gate OFF, ``claude_cli_wrapper_v2.py`` must behave identically to
the production wrapper on a curated prompt corpus — the Fast-Lane shipping
plan depends on this for safe default-off rollout. With the gate ON, three
new routing decisions must apply:

1. Team-App orchestrator prompts → ``orchestration-cheap`` class → Sonnet.
2. ``continuation`` prompts (go on / continue) → ``cheap-candidate`` class →
   also set model to Haiku (production sets effort only).
3. Existing ``safe-cheap`` behavior (commit / summarize / diff) is unchanged.
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any, Callable

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]

# The wrappers import task_family_store at module-top before their own
# sys.path insertion runs. Pre-add src/mcp so both wrappers can be loaded here.
_SRC_MCP = str(REPO_ROOT / "src" / "mcp")
if _SRC_MCP not in sys.path:
    sys.path.insert(0, _SRC_MCP)
_REPO_ROOT_STR = str(REPO_ROOT)
if _REPO_ROOT_STR not in sys.path:
    sys.path.insert(0, _REPO_ROOT_STR)


def _load_wrapper(relative_path: str, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, REPO_ROOT / relative_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def v2():
    return _load_wrapper("ai_wrappers/claude_cli_wrapper_v2.py", "claude_cli_wrapper_v2")


@pytest.fixture(scope="module")
def prod():
    return _load_wrapper("src/mcp/claude_cli_wrapper.py", "claude_cli_wrapper_prod")


@pytest.fixture
def v2_off(monkeypatch):
    monkeypatch.delenv("WIZARD_CLAUDE_ROUTE_V2", raising=False)


@pytest.fixture
def v2_on(monkeypatch):
    monkeypatch.setenv("WIZARD_CLAUDE_ROUTE_V2", "1")
    for var in (
        "WIZARD_CLAUDE_ORCH_MODEL",
        "WIZARD_CLAUDE_CHEAP_CANDIDATE_MODEL",
        "WIZARD_CLAUDE_SAFE_MODEL",
    ):
        monkeypatch.delenv(var, raising=False)


# --- Parity corpus: v2 (gate off) must match production --------------------

PARITY_PROMPTS = [
    "please write a commit message for this change",
    "summarize the failing test output",
    "please continue",
    "go on",
    "refactor this module",
    "explain the overall architecture",
    "what is the status of the branch",
    "xyzzy plugh",  # standard fallback
]


@pytest.mark.parametrize("prompt", PARITY_PROMPTS)
def test_classify_route_parity_when_v2_off(v2, prod, v2_off, prompt):
    assert v2.classify_route(prompt) == prod.classify_route(prompt)


@pytest.mark.parametrize("prompt", PARITY_PROMPTS)
def test_settings_parity_when_v2_off(v2, prod, v2_off, prompt):
    v2_s = v2.choose_route_settings(prompt)
    prod_s = prod.choose_route_settings(prompt)
    assert v2_s["route"] == prod_s["route"]
    assert v2_s["model"] == prod_s["model"]
    assert v2_s["effort"] == prod_s["effort"]


# --- V2 ON: orchestration routes to sonnet ---------------------------------

ORCHESTRATION_PROMPTS = [
    "You are Wizard Erasmus, leading a small software team in Team App. Provide a concrete plan.",
    "You are worker-2. Report progress on your assignment and continue.",
    "Team App could not schedule your plan yet. Fix the worker structure. WORKER_COUNT: <1-3>.",
    "Peer supervision note from Fenrus inside Wizard Team App.",
]


@pytest.mark.parametrize("prompt", ORCHESTRATION_PROMPTS)
def test_orchestration_routes_to_sonnet_when_v2_on(v2, v2_on, prompt):
    settings = v2.choose_route_settings(prompt)
    assert settings["route"]["class"] == "orchestration-cheap"
    assert settings["model"] == "sonnet"
    assert settings["effort"] == ""


def test_orchestration_model_env_override_when_v2_on(v2, v2_on, monkeypatch):
    monkeypatch.setenv("WIZARD_CLAUDE_ORCH_MODEL", "haiku")
    prompt = "You are Wizard Erasmus, leading the team."
    settings = v2.choose_route_settings(prompt)
    assert settings["model"] == "haiku"


def test_orchestration_not_detected_when_v2_off(v2, v2_off):
    # Same prompt under gate-off must NOT route to orchestration-cheap.
    prompt = "You are Wizard Erasmus, leading a small software team."
    settings = v2.choose_route_settings(prompt)
    assert settings["route"]["class"] != "orchestration-cheap"


# --- V2 ON: continuation also gets a cheaper model -------------------------

CONTINUATION_PROMPTS = ["please continue", "go on", "proceed"]


@pytest.mark.parametrize("prompt", CONTINUATION_PROMPTS[:2])  # 'proceed' not in regex
def test_continuation_adds_haiku_model_when_v2_on(v2, v2_on, prompt):
    settings = v2.choose_route_settings(prompt)
    assert settings["route"]["class"] == "cheap-candidate"
    assert settings["model"] == "haiku"
    assert settings["effort"] == "low"


def test_continuation_keeps_prod_behavior_when_v2_off(v2, v2_off):
    settings = v2.choose_route_settings("please continue")
    assert settings["route"]["class"] == "cheap-candidate"
    assert settings["model"] == ""  # prod behavior: effort only
    assert settings["effort"] == "low"


def test_continuation_model_env_override_when_v2_on(v2, v2_on, monkeypatch):
    monkeypatch.setenv("WIZARD_CLAUDE_CHEAP_CANDIDATE_MODEL", "sonnet")
    settings = v2.choose_route_settings("please continue")
    assert settings["model"] == "sonnet"


# --- V2 ON: safe-cheap (commit/summarize/diff) unchanged from production ---

def test_safe_cheap_unchanged_when_v2_on(v2, prod, v2_on):
    prompt = "please write a commit message"
    assert v2.choose_route_settings(prompt)["model"] == prod.choose_route_settings(prompt)["model"]


# --- V2 ON: deep prompts still route to 'deep' (orchestration comes after) -

def test_deep_prompts_still_deep_when_v2_on(v2, v2_on):
    # "You are Wizard Erasmus ... please debug" contains both orchestrator and
    # deep signals. Deep must win because it runs first in classify_route.
    prompt = "You are Wizard Erasmus. Please debug the subtle race in the scheduler."
    route = v2.classify_route(prompt)
    assert route["class"] == "deep"
