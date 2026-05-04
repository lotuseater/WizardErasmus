"""Tests for the cognitive_pulse_hook emission dedupe cooldown.

Borrowed pattern from Codex commit f92193a30d (10-min cooldown on
auto-self-review reminders). Analog for Claude: when the user types
N quick prompts that yield identical pulse output, only emit once
within the cooldown window.
"""

from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch


_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import cognitive_pulse_hook as cph  # noqa: E402


CTX_A = (
    "<cognitive-pulse-hook budget=\"standard\">\n"
    "Pulse: 3 relevant memories, 2 signals, context=standard.\n"
    "Signals:\n- CAUTION: Security-sensitive operation\n"
    "</cognitive-pulse-hook>"
)
CTX_A_DIFFERENT_BUDGET = (
    "<cognitive-pulse-hook budget=\"compact\">\n"
    "Pulse: 3 relevant memories, 2 signals, context=standard.\n"
    "Signals:\n- CAUTION: Security-sensitive operation\n"
    "</cognitive-pulse-hook>"
)
CTX_B = (
    "<cognitive-pulse-hook budget=\"standard\">\n"
    "Pulse: different signals.\n"
    "Signals:\n- ANTI-PATTERN: Retry detected\n"
    "</cognitive-pulse-hook>"
)


class FingerprintTests(unittest.TestCase):
    def test_budget_difference_does_not_change_fingerprint(self):
        # Otherwise rapid compact↔standard shifts would let identical
        # signal sets re-emit and waste tokens.
        self.assertEqual(
            cph._context_fingerprint(CTX_A),
            cph._context_fingerprint(CTX_A_DIFFERENT_BUDGET),
        )

    def test_content_difference_changes_fingerprint(self):
        self.assertNotEqual(
            cph._context_fingerprint(CTX_A),
            cph._context_fingerprint(CTX_B),
        )

    def test_fingerprint_is_short_and_stable(self):
        fp = cph._context_fingerprint(CTX_A)
        self.assertEqual(len(fp), 16)
        self.assertEqual(fp, cph._context_fingerprint(CTX_A))


class DedupeCooldownTests(unittest.TestCase):
    def setUp(self):
        # In-memory state surrogate so we don't pollute real session state.
        self._state = {}
        self._state_patch = patch.multiple(
            "hook_utils",
            load_session_state=lambda cwd, sid: dict(self._state),
            save_session_state=lambda state, cwd, sid: self._state.update(state),
            create=False,
        )
        # The hook imports hook_utils inside _should_skip_emission, so we
        # patch the module attributes directly via a fake module instead.
        self._fake_hook_utils()

    def _fake_hook_utils(self):
        import types
        fake = types.ModuleType("hook_utils")
        fake.load_session_state = lambda cwd, sid: dict(self._state)
        fake.save_session_state = lambda state, cwd, sid: self._state.update(state)
        sys.modules["hook_utils"] = fake

    def tearDown(self):
        sys.modules.pop("hook_utils", None)
        self._state.clear()

    def test_first_emission_passes(self):
        skipped = cph._should_skip_emission(CTX_A, "C:/x", "sess1")
        self.assertFalse(skipped)
        self.assertEqual(self._state.get("last_pulse_emit_fp"),
                         cph._context_fingerprint(CTX_A))

    def test_identical_re_emission_within_cooldown_is_skipped(self):
        cph._should_skip_emission(CTX_A, "C:/x", "sess1")
        skipped = cph._should_skip_emission(CTX_A, "C:/x", "sess1")
        self.assertTrue(skipped, "second identical emission within cooldown must be skipped")

    def test_different_content_passes_even_within_cooldown(self):
        cph._should_skip_emission(CTX_A, "C:/x", "sess1")
        skipped = cph._should_skip_emission(CTX_B, "C:/x", "sess1")
        self.assertFalse(skipped, "different content must always be allowed through")

    def test_after_cooldown_same_content_passes(self):
        cph._should_skip_emission(CTX_A, "C:/x", "sess1")
        # Backdate the stored timestamp past the cooldown window.
        self._state["last_pulse_emit_time"] = time.time() - cph._EMIT_COOLDOWN_SECONDS - 1
        skipped = cph._should_skip_emission(CTX_A, "C:/x", "sess1")
        self.assertFalse(skipped)

    def test_failure_in_state_load_does_not_block_emission(self):
        # Simulate hook_utils import failing — the dedupe helper must
        # fail-open so an actual signal still reaches Claude.
        sys.modules["hook_utils"] = None  # type: ignore[assignment]
        try:
            skipped = cph._should_skip_emission(CTX_A, "C:/x", "sess1")
        finally:
            self._fake_hook_utils()
        self.assertFalse(skipped)


if __name__ == "__main__":
    unittest.main()
