import io
import json
from unittest.mock import patch

import cognitive_pulse_hook
import visual_verify_hook


def _run_hook_main(module, event: dict):
    stdin = io.StringIO(json.dumps(event))
    stdout = io.StringIO()
    with patch("sys.stdin", stdin), patch("sys.stdout", stdout):
        try:
            module.main()
        except SystemExit:
            pass
    payload = stdout.getvalue().strip()
    return json.loads(payload) if payload else None


def test_cognitive_pulse_hook_skips_low_value_prompt_injection():
    pulse = {
        "status": "ok",
        "summary": "No cognitive signals. Proceed normally.",
        "signals": [],
        "actions": [],
        "context_budget": "compact",
        "needs_prepare_context": False,
        "prepare_reason": "weighted score 1.2 stayed below threshold",
        "risk_score": 1.0,
        "complexity_score": 1.1,
        "novelty_score": 0.5,
        "retry_score": 0.0,
    }
    should_emit, reason = cognitive_pulse_hook.should_emit_additional_context(pulse)
    assert should_emit is False
    assert reason == ""


def test_cognitive_pulse_hook_emits_for_prepare_context_and_formats_compactly():
    pulse = {
        "status": "ok",
        "summary": "Cognitive pulse: 2 relevant memories, 4 signals, context=compact.",
        "signals": [
            "REVIEW: 3 memories due for spaced review",
            "PATTERN: Rapid messages — user may be frustrated or testing",
            "CAUTION: Security-sensitive operation",
            "ERROR DETECTED: Use error_diagnosis for structured analysis",
        ],
        "actions": ["error_diagnosis", "smart_test", "prepare_context"],
        "relevant_memories": [
            {
                "type": "episodic",
                "title": "NOMINMAX fixes Windows.h max conflict",
                "confidence": 0.91,
                "preview": "Define NOMINMAX before including Windows.h in MSVC builds.",
            },
            {
                "type": "semantic",
                "title": "Association only",
                "confidence": 0.2,
                "preview": "Weak memory",
                "source": "association",
            },
        ],
        "compiled_procedure": {
            "name": "fix_windows_build",
            "success_count": 4,
            "steps": ["Add NOMINMAX before Windows.h", "Rebuild"],
        },
        "context_budget": "compact",
        "needs_prepare_context": True,
        "prepare_reason": "hard trigger(s): repeated_failure",
        "hard_triggers": ["repeated_failure"],
        "action_type": "debug",
        "risk_score": 4.2,
        "complexity_score": 4.6,
        "novelty_score": 1.5,
        "retry_score": 6.1,
    }

    should_emit, reason = cognitive_pulse_hook.should_emit_additional_context(pulse)
    assert should_emit is True
    assert "repeated_failure" in reason

    context = cognitive_pulse_hook.format_context(pulse, reason)
    assert 'Injected because: hard trigger(s): repeated_failure' in context
    assert 'budget="compact"' in context
    assert "ERROR DETECTED" in context
    assert "CAUTION: Security-sensitive operation" in context
    assert "REVIEW: 3 memories due for spaced review" not in context
    assert "mcp__wizard__error_diagnosis" in context
    assert "mcp__wizard__smart_test" not in context
    assert "NOMINMAX fixes Windows.h max conflict" in context
    assert "Association only" not in context


def test_cognitive_pulse_hook_main_stays_silent_when_not_worth_injecting():
    pulse = {
        "status": "ok",
        "summary": "No cognitive signals. Proceed normally.",
        "signals": [],
        "actions": [],
        "context_budget": "compact",
        "needs_prepare_context": False,
        "prepare_reason": "weighted score 1.2 stayed below threshold",
        "risk_score": 1.0,
        "complexity_score": 1.1,
        "novelty_score": 0.5,
        "retry_score": 0.0,
    }

    event = {"prompt": "show me the repo structure", "cwd": "C:/Projects/Wizard_Erasmus", "session_id": "sess-1"}
    with patch.object(cognitive_pulse_hook, "run_pulse", return_value=pulse):
        output = _run_hook_main(cognitive_pulse_hook, event)
    assert output is None


def test_cognitive_pulse_hook_main_emits_when_context_is_actionable():
    pulse = {
        "status": "ok",
        "summary": "Cognitive pulse: 1 relevant memories, 2 signals, context=standard.",
        "signals": ["ERROR DETECTED: Use error_diagnosis for structured analysis"],
        "actions": ["error_diagnosis", "prepare_context"],
        "context_budget": "standard",
        "needs_prepare_context": True,
        "prepare_reason": "hard trigger(s): repeated_failure",
        "hard_triggers": ["repeated_failure"],
        "risk_score": 3.8,
        "complexity_score": 4.1,
        "novelty_score": 2.0,
        "retry_score": 5.2,
    }

    event = {"prompt": "fix the same build error again", "cwd": "C:/Projects/Wizard_Erasmus", "session_id": "sess-2"}
    with patch.object(cognitive_pulse_hook, "run_pulse", return_value=pulse):
        output = _run_hook_main(cognitive_pulse_hook, event)
    assert output is not None
    assert "<cognitive-pulse-hook" in output["additionalContext"]
    assert "error_diagnosis" in output["additionalContext"]


def test_visual_verify_hook_skips_routine_success_state():
    visual_verify_hook._last_scan_text.clear()
    summary = visual_verify_hook.extract_visual_context(
        "Build passed successfully\nPS C:\\repo>",
        [],
        "Bash",
        "success",
    )
    assert summary is not None
    assert visual_verify_hook.should_emit_visual_context(summary, "Bash") is False


def test_visual_verify_hook_emits_on_errors_and_new_visual_content():
    visual_verify_hook._last_scan_text.clear()
    visual_verify_hook.extract_visual_context("Build passed\nPS C:\\repo>", [], "Bash", "success")
    summary = visual_verify_hook.extract_visual_context(
        "fatal error C1083: cannot open include file\nwarning: stale object\nPS C:\\repo>",
        [],
        "Bash",
        "success",
    )
    assert summary is not None
    assert "ERRORS_VISIBLE" in summary["patterns"]
    assert visual_verify_hook.should_emit_visual_context(summary, "Bash") is True
