"""C3 regression: cross-directory isolation of edit_invalidate_hook.

The hook is supposed to invalidate Grep/Glob/Bash entries whose `path`
argument overlaps the directory of the edited file, NOT all entries in
the project. Before C3 (plan 2026-04-20) a naive implementation wiped
all cacheable-tree entries project-wide on every Edit, which drove
invalidations to 44 % of all cache churn (155 of 349 lookups over 7
days).

This test exercises the hook end-to-end against a real on-disk tool_cache
DB, seeds Grep entries in two sibling subdirs, edits one file, and
asserts the cross-directory entry SURVIVES while the same-directory
entry is purged.
"""

from __future__ import annotations

import io
import json
import os
import sys
import time
import unittest
from pathlib import Path


_HOOKS_DIR = Path(__file__).resolve().parent / "hooks"
_MCP_DIR = Path(__file__).resolve().parent
if str(_HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(_HOOKS_DIR))
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))


class CrossDirScopeTests(unittest.TestCase):
    def setUp(self):
        # Point the cache module at a throw-away SQLite inside the test's
        # temp dir so production caches are never touched.
        import tempfile
        self.tmp = Path(tempfile.mkdtemp(prefix="wizcache_c3_"))
        os.environ["WIZARD_TOOL_CACHE_DIR"] = str(self.tmp)
        # Pin the active project dir so edit_invalidate_hook's resolver lands
        # on the same string we seed entries under. Without this it walks up
        # for .git/ (not present) and falls back to cwd, which doesn't match.
        self._project_path = self.tmp / "proj"
        os.environ["CLAUDE_PROJECT_DIR"] = str(self._project_path)
        # Refresh module-level state to pick up the env vars set above.
        # IMPORTANT: use importlib.reload, NOT pop+re-import. Other test
        # files (test_edit_invalidate_hook.py) import these modules at
        # module-load time and hold a reference; pop+re-import creates a
        # NEW module object in sys.modules so their later
        # `importlib.reload(H)` calls raise "module not in sys.modules"
        # because the H they hold is the OLD object. reload() refreshes
        # the existing module in place, preserving identity.
        import importlib as _il
        import tool_cache as tc
        import cache_config  # noqa: F401  — touched by edit_invalidate_hook
        import edit_invalidate_hook as H
        _il.reload(tc)
        _il.reload(cache_config)
        _il.reload(H)
        self.tc = tc
        self.H = H
        # Build a fake project with two sibling dirs.
        self.project = self.tmp / "proj"
        (self.project / "subA").mkdir(parents=True)
        (self.project / "subB").mkdir(parents=True)
        self.file_a = self.project / "subA" / "module.py"
        self.file_b = self.project / "subB" / "other.py"
        self.file_a.write_text("a = 1\n")
        self.file_b.write_text("b = 2\n")

    def tearDown(self):
        os.environ.pop("WIZARD_TOOL_CACHE_DIR", None)
        os.environ.pop("CLAUDE_PROJECT_DIR", None)
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        # Do NOT pop these modules from sys.modules here. Other test files
        # (e.g. test_edit_invalidate_hook.py) import edit_invalidate_hook at
        # module load time and later call importlib.reload(H) inside tests;
        # reload() requires the module to still be in sys.modules. Popping
        # in tearDown breaks those reload calls with "module not in
        # sys.modules" ImportError. The setUp above re-pops on every test
        # entry to force fresh state, which is sufficient for this class's
        # own isolation; cross-test cleanup is the wrong place to do it.

    def _seed_grep(self, path_arg: str) -> str:
        """Seed a Grep entry under `path_arg` and return its cache key."""
        tool_input = {"pattern": "foo", "path": path_arg}
        key = self.tc.canonical_key("Grep", tool_input)
        self.tc.put(
            key=key,
            tool_name="Grep",
            canonical_input=json.dumps(tool_input, sort_keys=True),
            output_text=f"foo\n",
            file_deps=[],
            project_dir=str(self.project),
            ttl=0,
            source_agent="test",
        )
        # Sanity: entry IS present.
        self.assertIsNotNone(self.tc.get(key))
        return key

    def _fire_edit_hook(self, path: Path):
        """Send an Edit event through the hook's main()."""
        payload = {
            "tool_name": "Edit",
            "tool_input": {
                "file_path": str(path),
                "old_string": "a = 1",
                "new_string": "a = 2",
            },
            "tool_response": {"content": "ok", "is_error": False},
        }
        old_stdin = sys.stdin
        sys.stdin = io.StringIO(json.dumps(payload))
        try:
            self.H.main()
        finally:
            sys.stdin = old_stdin

    def test_same_dir_grep_is_purged(self):
        key_a = self._seed_grep(str(self.project / "subA"))
        self._fire_edit_hook(self.file_a)
        self.assertIsNone(
            self.tc.get(key_a),
            "Grep entry in the edited directory should be invalidated",
        )

    def test_sibling_dir_grep_survives(self):
        key_b = self._seed_grep(str(self.project / "subB"))
        self._fire_edit_hook(self.file_a)
        self.assertIsNotNone(
            self.tc.get(key_b),
            "Grep entry in a SIBLING directory must NOT be purged when "
            "only a file in subA was edited",
        )

    def test_pathless_grep_is_purged_conservatively(self):
        """Grep entries with no explicit path are tree-wide by definition
        (whole-project search) so they must be purged on any edit."""
        tool_input = {"pattern": "foo"}
        key = self.tc.canonical_key("Grep", tool_input)
        self.tc.put(
            key=key,
            tool_name="Grep",
            canonical_input=json.dumps(tool_input, sort_keys=True),
            output_text="foo\n",
            file_deps=[],
            project_dir=str(self.project),
            ttl=0,
            source_agent="test",
        )
        self.assertIsNotNone(self.tc.get(key))
        self._fire_edit_hook(self.file_a)
        self.assertIsNone(
            self.tc.get(key),
            "Path-less Grep spans the whole project and must be purged",
        )

    def test_git_checkout_is_project_wide(self):
        """Full-project mutators (git checkout / reset / pull) should still
        invalidate every tree-cached entry, even in sibling directories.
        This locks in the scope='all' branch of the hook."""
        key_a = self._seed_grep(str(self.project / "subA"))
        key_b = self._seed_grep(str(self.project / "subB"))
        payload = {
            "tool_name": "Bash",
            "tool_input": {"command": "git checkout main"},
            "tool_response": {"output": "", "is_error": False},
        }
        old_stdin = sys.stdin
        sys.stdin = io.StringIO(json.dumps(payload))
        try:
            self.H.main()
        finally:
            sys.stdin = old_stdin
        self.assertIsNone(self.tc.get(key_a))
        self.assertIsNone(self.tc.get(key_b))


if __name__ == "__main__":
    unittest.main()
