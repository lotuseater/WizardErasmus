"""Unit tests for T1.3 — Read whole-file caching + in-process slice satisfaction.

Covers both halves of the feature:
  - posttool_cache_hook: after a partial Read, also caches the full file under
    the no-offset/no-limit key so the next partial read of the same path can
    be satisfied without calling the tool.
  - pretool_cache_hook: when a Read with offset/limit misses the exact key,
    check the full-file key; if present and mtime unchanged, slice in-process
    and emit a cache-hit hookSpecificOutput.

Claude_Cache_Audit_2026_04_17 flagged slice-only caching as the single biggest
local-cache gap (~1 of 21 real Read hits). This test pack verifies the fix.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


PRE_HOOK = Path(__file__).resolve().parent / "hooks" / "pretool_cache_hook.py"
POST_HOOK = Path(__file__).resolve().parent / "hooks" / "posttool_cache_hook.py"


def _run(hook_path: Path, event: dict, env_overrides: dict) -> dict:
    env = os.environ.copy()
    env.update(env_overrides)
    r = subprocess.run(
        [sys.executable, str(hook_path)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
    )
    parsed = None
    out = r.stdout.strip()
    if out:
        try:
            parsed = json.loads(out)
        except Exception:
            parsed = None
    return {"stdout": r.stdout, "stderr": r.stderr, "parsed": parsed, "rc": r.returncode}


def _read_envelope(path: str, content: str) -> str:
    return json.dumps({"type": "text", "file": {"filePath": path, "content": content}})


class ReadSliceCacheTests(unittest.TestCase):

    def setUp(self):
        self.td = Path(tempfile.mkdtemp(prefix="read_slice_cache_"))
        self.cache_dir = self.td / "cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.file = self.td / "target.txt"
        self.file.write_text(
            "\n".join(f"line{i}" for i in range(1, 21)) + "\n",
            encoding="utf-8",
        )
        self.env = {
            "WIZARD_TOOL_CACHE_DIR": str(self.cache_dir),
            "CLAUDE_SESSION_ID": "test-slice-cache",
            "WIZARD_AGENT": "claude",
        }

    def tearDown(self):
        import shutil
        shutil.rmtree(self.td, ignore_errors=True)

    def _posttool_read_event(self, offset=None, limit=None):
        content_lines = self.file.read_text(encoding="utf-8").splitlines(keepends=True)
        if offset is not None or limit is not None:
            start = max(0, (offset or 1) - 1)
            end = start + limit if limit else len(content_lines)
            slice_content = "".join(content_lines[start:end])
        else:
            slice_content = "".join(content_lines)
        tool_input = {"file_path": str(self.file)}
        if offset is not None:
            tool_input["offset"] = offset
        if limit is not None:
            tool_input["limit"] = limit
        return {
            "tool_name": "Read",
            "tool_input": tool_input,
            "tool_response": {
                "content": _read_envelope(str(self.file), slice_content),
            },
        }

    def _pretool_read_event(self, offset=None, limit=None):
        tool_input = {"file_path": str(self.file)}
        if offset is not None:
            tool_input["offset"] = offset
        if limit is not None:
            tool_input["limit"] = limit
        return {"tool_name": "Read", "tool_input": tool_input}

    def test_full_file_cache_satisfies_later_slice(self):
        """Posttool of a whole-file Read populates the full-file entry.
        A later partial Read hits that entry and is sliced in-process."""
        # Whole-file read, caches directly under the full-file key.
        r = _run(POST_HOOK, self._posttool_read_event(), self.env)
        self.assertEqual(r["rc"], 0, r)
        # Now a partial read should slice the cached whole file.
        r = _run(PRE_HOOK, self._pretool_read_event(offset=3, limit=2), self.env)
        self.assertIsNotNone(r["parsed"], r)
        hso = r["parsed"]["hookSpecificOutput"]
        self.assertEqual(hso["permissionDecision"], "deny")
        self.assertIn("slice", hso["permissionDecisionReason"].lower())
        # additionalContext must carry exactly lines 3..4
        env = json.loads(hso["additionalContext"])
        self.assertEqual(env["file"]["content"], "line3\nline4\n")

        import importlib
        import sys as _sys

        _sys.path.insert(0, str(Path(__file__).resolve().parent))
        old_cache_dir = os.environ.get("WIZARD_TOOL_CACHE_DIR")
        os.environ["WIZARD_TOOL_CACHE_DIR"] = str(self.cache_dir)
        try:
            if "tool_cache" in _sys.modules:
                tc = importlib.reload(_sys.modules["tool_cache"])
            else:
                import tool_cache as tc  # type: ignore
            full_key = tc.canonical_key("Read", {"file_path": str(self.file)})
            row = tc._conn().execute(
                "SELECT hit_count, bytes_out FROM tool_cache WHERE key = ?",
                (full_key,),
            ).fetchone()
            stats = tc.stats(since_days=1)
        finally:
            if old_cache_dir is None:
                os.environ.pop("WIZARD_TOOL_CACHE_DIR", None)
            else:
                os.environ["WIZARD_TOOL_CACHE_DIR"] = old_cache_dir
        self.assertIsNotNone(row)
        self.assertEqual(row[0], 1)
        self.assertEqual(stats["hits"], 1)
        self.assertEqual(stats["bytes_saved"], row[1])

    def test_slice_read_also_caches_full_file(self):
        """A partial Read via posttool should ALSO cache the whole file from
        disk so a subsequent partial read of a different window hits."""
        # Partial read posttool — hook reads full file from disk for the slice cache.
        r = _run(POST_HOOK, self._posttool_read_event(offset=1, limit=5), self.env)
        self.assertEqual(r["rc"], 0, r)
        # Different partial read should now hit the slice cache.
        r = _run(PRE_HOOK, self._pretool_read_event(offset=10, limit=3), self.env)
        self.assertIsNotNone(r["parsed"], r)
        env = json.loads(r["parsed"]["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(env["file"]["content"], "line10\nline11\nline12\n")

    def test_partial_posttool_full_file_probe_does_not_log_no_entry(self):
        """The write-path existence check for the whole-file key must be a
        silent probe, not a normal get(). Otherwise every partial Read warm
        populates telemetry with a fake `Read/no_entry` miss."""
        r = _run(POST_HOOK, self._posttool_read_event(offset=1, limit=5), self.env)
        self.assertEqual(r["rc"], 0, r)

        import importlib
        import sys as _sys

        _sys.path.insert(0, str(Path(__file__).resolve().parent))
        old_cache_dir = os.environ.get("WIZARD_TOOL_CACHE_DIR")
        os.environ["WIZARD_TOOL_CACHE_DIR"] = str(self.cache_dir)
        try:
            if "tool_cache" in _sys.modules:
                tc = importlib.reload(_sys.modules["tool_cache"])
            else:
                import tool_cache as tc  # type: ignore
            report = tc.miss_reason_stats(since_days=1)
        finally:
            if old_cache_dir is None:
                os.environ.pop("WIZARD_TOOL_CACHE_DIR", None)
            else:
                os.environ["WIZARD_TOOL_CACHE_DIR"] = old_cache_dir
        self.assertEqual(report["by_reason"]["no_entry"], 0, report)

    def test_partial_pretool_full_file_fallback_probe_avoids_double_miss(self):
        """A partial Read miss should log exactly one `no_entry` for the
        requested slice. The whole-file fallback check must stay silent."""
        r = _run(PRE_HOOK, self._pretool_read_event(offset=1, limit=5), self.env)
        self.assertEqual(r["rc"], 0, r)
        self.assertIsNone(r["parsed"], r)

        import importlib
        import sys as _sys

        _sys.path.insert(0, str(Path(__file__).resolve().parent))
        old_cache_dir = os.environ.get("WIZARD_TOOL_CACHE_DIR")
        os.environ["WIZARD_TOOL_CACHE_DIR"] = str(self.cache_dir)
        try:
            if "tool_cache" in _sys.modules:
                tc = importlib.reload(_sys.modules["tool_cache"])
            else:
                import tool_cache as tc  # type: ignore
            report = tc.miss_reason_stats(since_days=1)
        finally:
            if old_cache_dir is None:
                os.environ.pop("WIZARD_TOOL_CACHE_DIR", None)
            else:
                os.environ["WIZARD_TOOL_CACHE_DIR"] = old_cache_dir
        self.assertEqual(report["per_tool"]["Read"]["no_entry"], 1, report)

    def test_mtime_change_invalidates_slice_cache(self):
        """Modifying the file between posttool and the next partial read must
        invalidate the whole-file entry (file_deps mtime drift)."""
        _run(POST_HOOK, self._posttool_read_event(), self.env)
        # Wait enough for mtime to tick, then rewrite.
        time.sleep(1.1)
        self.file.write_text("brand new content\n", encoding="utf-8")
        r = _run(PRE_HOOK, self._pretool_read_event(offset=1, limit=2), self.env)
        # Expect miss — silent allow, no JSON stdout.
        self.assertEqual(r["stdout"].strip(), "", r)

    def test_slice_output_envelope_malformed_falls_through(self):
        """If a cached Read envelope is somehow not the expected JSON shape,
        the slice helper returns None and the pretool hook falls through to
        miss rather than returning bogus content."""
        # Prime the full-file key with a deliberately bad envelope.
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).resolve().parent))
        os.environ["WIZARD_TOOL_CACHE_DIR"] = str(self.cache_dir)
        # Re-import tool_cache under the test cache dir.
        import importlib
        if "tool_cache" in _sys.modules:
            importlib.reload(_sys.modules["tool_cache"])
        import tool_cache  # type: ignore
        key = tool_cache.canonical_key("Read", {"file_path": str(self.file)})
        tool_cache.put(
            key=key,
            tool_name="Read",
            canonical_input=json.dumps({"file_path": str(self.file)}, sort_keys=True),
            output_text="NOT JSON",
            file_deps=[str(self.file)],
            project_dir=str(self.td),
            ttl=3600,
            source_agent="claude",
        )
        # Partial read — should fall through (no parsed stdout).
        r = _run(PRE_HOOK, self._pretool_read_event(offset=1, limit=2), self.env)
        self.assertEqual(r["stdout"].strip(), "", r)
        row = tool_cache._conn().execute(
            "SELECT hit_count FROM tool_cache WHERE key = ?",
            (key,),
        ).fetchone()
        stats = tool_cache.stats(since_days=1)
        self.assertEqual(row[0], 0)
        self.assertEqual(stats["hits"], 0)
        self.assertEqual(stats["bytes_saved"], 0)


if __name__ == "__main__":
    unittest.main()
