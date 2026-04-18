"""Unit tests for B3 — Read content-hash fallback (256 KB cap).

Claude_Cache_Audit_2026_04_19 / Cache_MissReason_Telemetry_2026_04_19 flagged
Read file_dep_changed (row 6, 40/2.4%) and the mtime-churn slice of Read
no_entry (row 2, 475/28.1%) as recoverable via content-hash fallback. When a
file's mtime bumps but its bytes are identical (format-on-save, repeated
`git checkout` of the same revision, save-without-change), the cache should
stay valid instead of evicting.

Bound: 256 KB. Large files still go through the mtime-only path — the hash
read cost isn't justified by the hit-rate gain, and the Read byte-budget
argument in the telemetry doc explicitly caps fallback scope to source-code-
sized inputs.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path


class ReadContentHashFallbackTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cache_hash_fallback_")
        os.environ["WIZARD_TOOL_CACHE_DIR"] = self.tmp
        # Force a clean tool_cache reimport so CACHE_DIR/DB_PATH pick up the
        # tmp env var and we don't pollute the developer's real cache.
        import importlib, sys
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        if "tool_cache" in sys.modules:
            del sys.modules["tool_cache"]
        import tool_cache  # noqa: F401
        self.tc = tool_cache

    def tearDown(self):
        try:
            self.tc._LOCAL.conn.close()
        except Exception:
            pass
        os.environ.pop("WIZARD_TOOL_CACHE_DIR", None)

    def _make_file(self, name: str, content: bytes) -> str:
        p = Path(self.tmp) / name
        p.write_bytes(content)
        return str(p)

    def test_put_stores_sha256_for_small_file(self):
        """Write path: _stat_dep_with_hash must stamp a sha256 field on the
        deps record when the file is under the cap."""
        path = self._make_file("small.txt", b"hello world\n")
        key = self.tc.canonical_key("Read", {"file_path": path})
        self.tc.put(key, "Read", json.dumps({"file_path": path}),
                    "cached-body", file_deps=[path])
        row = self.tc._conn().execute(
            "SELECT file_deps FROM tool_cache WHERE key = ?", (key,)
        ).fetchone()
        deps = json.loads(row[0])
        self.assertEqual(len(deps), 1)
        self.assertIn("sha256", deps[0], deps[0])
        # Sanity — sha256 is 64 hex chars
        self.assertEqual(len(deps[0]["sha256"]), 64)

    def test_mtime_bump_with_same_content_stays_fresh(self):
        """Core hit: rewrite file with identical bytes, mtime drifts. Cache
        must remain valid via the sha256 fallback."""
        path = self._make_file("same.py", b"# identical content\nx = 1\n")
        key = self.tc.canonical_key("Read", {"file_path": path})
        self.tc.put(key, "Read", json.dumps({"file_path": path}),
                    "the-cached-body", file_deps=[path])
        self.assertIsNotNone(self.tc.get(key, tool_name_hint="Read"))

        # Bump mtime by rewriting identical bytes AND forcing a different
        # mtime_ns via os.utime.
        time.sleep(0.02)
        Path(path).write_bytes(b"# identical content\nx = 1\n")
        # Force a mtime that's definitely different from the stored one.
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))

        hit = self.tc.get(key, tool_name_hint="Read")
        self.assertIsNotNone(hit, "same-content rewrite must not evict")
        self.assertEqual(hit.output_text, "the-cached-body")

    def test_mtime_bump_with_different_content_invalidates(self):
        """Negative control: real content change still evicts. The hash
        fallback must NOT paper over actual modifications."""
        path = self._make_file("diff.py", b"# v1\n")
        key = self.tc.canonical_key("Read", {"file_path": path})
        self.tc.put(key, "Read", json.dumps({"file_path": path}),
                    "v1-body", file_deps=[path])
        self.assertIsNotNone(self.tc.get(key, tool_name_hint="Read"))

        time.sleep(0.02)
        Path(path).write_bytes(b"# v2 - genuinely different bytes\n")
        self.assertIsNone(
            self.tc.get(key, tool_name_hint="Read"),
            "real content change must invalidate even under hash fallback",
        )

    def test_large_file_above_cap_skips_hash(self):
        """Files larger than the 256 KB cap don't get a stored sha256 and
        fall back to the pre-B3 mtime-only behavior — mtime drift evicts."""
        big_bytes = b"x" * (self.tc._CONTENT_HASH_BYTES_CAP + 1)
        path = self._make_file("big.bin", big_bytes)
        key = self.tc.canonical_key("Read", {"file_path": path})
        self.tc.put(key, "Read", json.dumps({"file_path": path}),
                    "big-body", file_deps=[path])
        # Confirm no sha256 was stored.
        row = self.tc._conn().execute(
            "SELECT file_deps FROM tool_cache WHERE key = ?", (key,)
        ).fetchone()
        deps = json.loads(row[0])
        self.assertNotIn("sha256", deps[0],
                         "files above the cap must not store a hash")

        # Now rewrite with identical bytes — mtime changes. With no stored
        # hash, the fallback short-circuits and the entry must evict.
        time.sleep(0.02)
        Path(path).write_bytes(big_bytes)
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
        self.assertIsNone(
            self.tc.get(key, tool_name_hint="Read"),
            "above-cap files keep mtime-only semantics",
        )

    def test_file_at_exactly_cap_gets_hash(self):
        """Boundary: a file exactly at _CONTENT_HASH_BYTES_CAP bytes is
        included in the fallback (inclusive upper bound)."""
        exact = b"a" * self.tc._CONTENT_HASH_BYTES_CAP
        path = self._make_file("exact.bin", exact)
        key = self.tc.canonical_key("Read", {"file_path": path})
        self.tc.put(key, "Read", json.dumps({"file_path": path}),
                    "exact-body", file_deps=[path])
        row = self.tc._conn().execute(
            "SELECT file_deps FROM tool_cache WHERE key = ?", (key,)
        ).fetchone()
        deps = json.loads(row[0])
        self.assertIn("sha256", deps[0], deps[0])

    def test_file_grew_past_cap_after_put_still_evicts(self):
        """TOCTOU guard: a file that was small at put() time but grew past
        the cap by get() time must evict. _read_content_hash caps the read
        at max_bytes to avoid paying unbounded I/O on compromised inputs.
        """
        path = self._make_file("grew.txt", b"tiny\n")
        key = self.tc.canonical_key("Read", {"file_path": path})
        self.tc.put(key, "Read", json.dumps({"file_path": path}),
                    "tiny-body", file_deps=[path])
        # Grow far past the cap.
        Path(path).write_bytes(b"y" * (self.tc._CONTENT_HASH_BYTES_CAP + 10))
        # Size drift + cur_size above cap → fallback skipped → evict.
        self.assertIsNone(self.tc.get(key, tool_name_hint="Read"))


class ReadContentHashDirectTests(unittest.TestCase):
    """Direct tests for the helper surface exposed by B3."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="hash_helper_")
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        if "tool_cache" in sys.modules:
            del sys.modules["tool_cache"]
        import tool_cache
        self.tc = tool_cache

    def tearDown(self):
        try:
            self.tc._LOCAL.conn.close()
        except Exception:
            pass

    def test_read_content_hash_matches_stdlib(self):
        import hashlib
        p = Path(self.tmp) / "h.txt"
        p.write_bytes(b"0123456789" * 100)
        expected = hashlib.sha256(p.read_bytes()).hexdigest()
        self.assertEqual(self.tc._read_content_hash(str(p)), expected)

    def test_read_content_hash_returns_none_for_oversize(self):
        p = Path(self.tmp) / "too_big.bin"
        p.write_bytes(b"Z" * (self.tc._CONTENT_HASH_BYTES_CAP + 1))
        self.assertIsNone(self.tc._read_content_hash(str(p)))

    def test_read_content_hash_none_on_missing_file(self):
        self.assertIsNone(self.tc._read_content_hash(str(Path(self.tmp) / "nope")))

    def test_stat_dep_with_hash_stamps_sha_for_small(self):
        p = Path(self.tmp) / "s.txt"
        p.write_bytes(b"hi")
        rec = self.tc._stat_dep_with_hash(str(p))
        self.assertIsNotNone(rec)
        self.assertIn("sha256", rec)

    def test_stat_dep_with_hash_omits_sha_for_missing(self):
        rec = self.tc._stat_dep_with_hash(str(Path(self.tmp) / "gone"))
        self.assertIsNotNone(rec)  # FileNotFoundError path returns a record
        self.assertNotIn("sha256", rec)


if __name__ == "__main__":
    unittest.main()
