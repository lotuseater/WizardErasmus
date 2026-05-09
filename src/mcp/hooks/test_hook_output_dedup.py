#!/usr/bin/env python3
"""Unit tests for hook_output_dedup.

Each test resets state via ``reset()`` so test ordering doesn't matter.
"""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import hook_output_dedup as dedup  # noqa: E402


class HookOutputDedupTests(unittest.TestCase):
    def setUp(self):
        # Use a per-test temp cache so concurrent test runs don't collide.
        import tempfile
        from pathlib import Path
        self._tmpdir = tempfile.mkdtemp(prefix="dedup_test_")
        self._patch = mock.patch.object(
            dedup, "_CACHE_PATH", Path(self._tmpdir) / "cache.json"
        )
        self._patch.start()
        dedup.reset()

    def tearDown(self):
        self._patch.stop()
        import shutil
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def test_first_emission_returns_true(self):
        self.assertTrue(dedup.should_emit("h1", "first content"))

    def test_identical_re_emission_returns_false(self):
        self.assertTrue(dedup.should_emit("h1", "same content"))
        self.assertFalse(dedup.should_emit("h1", "same content"))

    def test_different_content_re_emission_returns_true(self):
        self.assertTrue(dedup.should_emit("h1", "alpha"))
        self.assertTrue(dedup.should_emit("h1", "beta"))

    def test_different_hooks_dont_collide(self):
        self.assertTrue(dedup.should_emit("h1", "shared"))
        self.assertTrue(dedup.should_emit("h2", "shared"))  # different hook → emit
        self.assertFalse(dedup.should_emit("h1", "shared"))  # same hook → suppress

    def test_ttl_expiry_re_emits(self):
        self.assertTrue(dedup.should_emit("h1", "content", ttl_seconds=0.05))
        import time as t
        t.sleep(0.1)
        self.assertTrue(dedup.should_emit("h1", "content", ttl_seconds=0.05))

    def test_empty_content_always_emits(self):
        # Empty content shouldn't poison the cache.
        self.assertTrue(dedup.should_emit("h1", ""))
        self.assertTrue(dedup.should_emit("h1", ""))

    def test_disabled_env_always_emits(self):
        with mock.patch.dict(os.environ, {"WIZARD_HOOK_DEDUP_DISABLE": "1"}):
            self.assertTrue(dedup.should_emit("h1", "content"))
            self.assertTrue(dedup.should_emit("h1", "content"))

    def test_lru_cap_prunes_oldest(self):
        # Fill beyond cap; oldest entry should be evicted.
        for i in range(dedup.MAX_HOOKS_TRACKED + 5):
            dedup.should_emit(f"hook_{i}", f"content_{i}")
        cache = dedup._load()
        self.assertLessEqual(len(cache), dedup.MAX_HOOKS_TRACKED)

    def test_reset_one_hook_only(self):
        dedup.should_emit("h1", "alpha")
        dedup.should_emit("h2", "beta")
        dedup.reset("h1")
        # h1 reset → fresh emit allowed
        self.assertTrue(dedup.should_emit("h1", "alpha"))
        # h2 unchanged → suppressed
        self.assertFalse(dedup.should_emit("h2", "beta"))

    def test_reset_all(self):
        dedup.should_emit("h1", "alpha")
        dedup.should_emit("h2", "beta")
        dedup.reset()
        self.assertTrue(dedup.should_emit("h1", "alpha"))
        self.assertTrue(dedup.should_emit("h2", "beta"))

    def test_corrupt_cache_file_does_not_crash(self):
        # Manually write garbage; _load should fail-open and return {}.
        dedup._CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        dedup._CACHE_PATH.write_text("{not-json,,,", encoding="utf-8")
        # Should still emit (no prior state recoverable).
        self.assertTrue(dedup.should_emit("h1", "content"))


if __name__ == "__main__":
    unittest.main()
