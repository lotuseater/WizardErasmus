"""Unit tests for src/mcp/tool_cache.py."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

# Isolate the cache to a temp directory before importing the module.
_TMP = tempfile.mkdtemp(prefix="wizard_tool_cache_test_")
os.environ["WIZARD_TOOL_CACHE_DIR"] = _TMP

sys.path.insert(0, str(Path(__file__).parent))
import tool_cache  # noqa: E402


class CanonicalKeyTests(unittest.TestCase):
    def test_path_case_and_slash_collapse(self):
        if sys.platform != "win32":
            self.skipTest("Windows path normalization only")
        k1 = tool_cache.canonical_key("Read", {"file_path": r"C:\Users\X\a.py"})
        k2 = tool_cache.canonical_key("Read", {"file_path": "c:/users/x/a.py"})
        k3 = tool_cache.canonical_key("Read", {"file_path": "C:/Users/X/a.py"})
        self.assertEqual(k1, k2)
        self.assertEqual(k2, k3)

    def test_ignored_keys_not_in_hash(self):
        k1 = tool_cache.canonical_key("Bash", {"command": "git status"})
        k2 = tool_cache.canonical_key(
            "Bash",
            {"command": "git status", "description": "Show working tree status"},
        )
        self.assertEqual(k1, k2)

    def test_bash_key_is_project_scoped(self):
        old_codex = os.environ.get("CODEX_PROJECT_DIR")
        old_claude = os.environ.get("CLAUDE_PROJECT_DIR")
        try:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
            os.environ["CODEX_PROJECT_DIR"] = "/tmp/project-a"
            k1 = tool_cache.canonical_key("Bash", {"command": "git status"})
            os.environ["CODEX_PROJECT_DIR"] = "/tmp/project-b"
            k2 = tool_cache.canonical_key("Bash", {"command": "git status"})
        finally:
            if old_codex is None:
                os.environ.pop("CODEX_PROJECT_DIR", None)
            else:
                os.environ["CODEX_PROJECT_DIR"] = old_codex
            if old_claude is None:
                os.environ.pop("CLAUDE_PROJECT_DIR", None)
            else:
                os.environ["CLAUDE_PROJECT_DIR"] = old_claude

        self.assertNotEqual(k1, k2)

    def test_different_tools_different_keys(self):
        self.assertNotEqual(
            tool_cache.canonical_key("Read", {"file_path": "/a"}),
            tool_cache.canonical_key("Grep", {"file_path": "/a"}),
        )

    def test_dict_order_independence(self):
        k1 = tool_cache.canonical_key("X", {"a": 1, "b": 2})
        k2 = tool_cache.canonical_key("X", {"b": 2, "a": 1})
        self.assertEqual(k1, k2)

    # ----- B4: Grep-specific canonicalization (telemetry row 4) -----

    def test_grep_minus_C_folds_to_context(self):
        """The Grep tool doc lists -C as an alias for `context`; both
        forms must hash to the same key."""
        k1 = tool_cache.canonical_key("Grep", {"pattern": "foo", "context": 3})
        k2 = tool_cache.canonical_key("Grep", {"pattern": "foo", "-C": 3})
        self.assertEqual(k1, k2)

    def test_grep_minus_C_yields_to_explicit_context(self):
        """If both `-C` and `context` are provided, the canonical form
        wins (we drop the alias, keep the documented key)."""
        k1 = tool_cache.canonical_key("Grep", {"pattern": "foo", "context": 5})
        k2 = tool_cache.canonical_key(
            "Grep", {"pattern": "foo", "context": 5, "-C": 99}
        )
        self.assertEqual(k1, k2)

    def test_grep_minus_n_default_dropped(self):
        """`-n: True` is the documented default for Grep; its presence
        must not produce a different cache key."""
        k1 = tool_cache.canonical_key("Grep", {"pattern": "bar"})
        k2 = tool_cache.canonical_key("Grep", {"pattern": "bar", "-n": True})
        self.assertEqual(k1, k2)

    def test_grep_minus_n_false_preserved(self):
        """`-n: False` is an explicit override and must be part of the
        key — otherwise cached output with line numbers would satisfy
        a caller that explicitly asked for no line numbers."""
        k1 = tool_cache.canonical_key("Grep", {"pattern": "bar"})
        k2 = tool_cache.canonical_key("Grep", {"pattern": "bar", "-n": False})
        self.assertNotEqual(k1, k2)

    def test_grep_relative_path_case_folded_on_windows(self):
        """Relative Grep paths differing only by case must fold to the
        same key on Windows. On POSIX this is a no-op (case matters)."""
        k1 = tool_cache.canonical_key("Grep", {"pattern": "x", "path": "src/mcp/hooks"})
        k2 = tool_cache.canonical_key("Grep", {"pattern": "x", "path": "Src/MCP/Hooks"})
        if sys.platform == "win32":
            self.assertEqual(k1, k2)
        else:
            self.assertNotEqual(k1, k2)

    def test_grep_backslash_path_folded_to_forward(self):
        """`src\\mcp` and `src/mcp` describe the same subtree on Windows
        and must hash identically for Grep."""
        if sys.platform != "win32":
            self.skipTest("slash normalization is Windows-only")
        k1 = tool_cache.canonical_key("Grep", {"pattern": "x", "path": r"src\mcp"})
        k2 = tool_cache.canonical_key("Grep", {"pattern": "x", "path": "src/mcp"})
        self.assertEqual(k1, k2)

    def test_grep_search_root_is_absolute_and_system_wide(self):
        old_codex = os.environ.get("CODEX_PROJECT_DIR")
        old_claude = os.environ.get("CLAUDE_PROJECT_DIR")
        try:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
            root_a = tempfile.mkdtemp(prefix="grep_root_a_")
            root_b = tempfile.mkdtemp(prefix="grep_root_b_")
            abs_src = os.path.join(root_a, "src")

            os.environ["CODEX_PROJECT_DIR"] = root_a
            rel_a = tool_cache.canonical_key("Grep", {"pattern": "needle", "path": "src"})
            no_path_a = tool_cache.canonical_key("Grep", {"pattern": "needle"})
            abs_a = tool_cache.canonical_key("Grep", {"pattern": "needle", "path": abs_src})

            os.environ["CODEX_PROJECT_DIR"] = root_b
            rel_b = tool_cache.canonical_key("Grep", {"pattern": "needle", "path": "src"})
            no_path_b = tool_cache.canonical_key("Grep", {"pattern": "needle"})
            abs_b = tool_cache.canonical_key("Grep", {"pattern": "needle", "path": abs_src})
        finally:
            if old_codex is None:
                os.environ.pop("CODEX_PROJECT_DIR", None)
            else:
                os.environ["CODEX_PROJECT_DIR"] = old_codex
            if old_claude is None:
                os.environ.pop("CLAUDE_PROJECT_DIR", None)
            else:
                os.environ["CLAUDE_PROJECT_DIR"] = old_claude

        self.assertNotEqual(rel_a, rel_b)
        self.assertNotEqual(no_path_a, no_path_b)
        self.assertEqual(rel_a, abs_a)
        self.assertEqual(abs_a, abs_b)

    def test_grep_normalization_guarded_to_grep_tool(self):
        """A non-Grep tool sending `path` / `-C` / `-n` must be untouched.
        This keeps the fold from leaking into user-defined MCP tools
        whose `path` is an opaque label, not a filesystem path."""
        # -C stays distinct on a non-Grep tool
        k1 = tool_cache.canonical_key("Other", {"pattern": "x", "context": 3})
        k2 = tool_cache.canonical_key("Other", {"pattern": "x", "-C": 3})
        self.assertNotEqual(k1, k2)
        # -n: True stays part of the key on non-Grep
        k3 = tool_cache.canonical_key("Other", {"pattern": "x"})
        k4 = tool_cache.canonical_key("Other", {"pattern": "x", "-n": True})
        self.assertNotEqual(k3, k4)

    # ----- B5: Glob empty-path fold (telemetry row 7) -----

    def test_glob_missing_path_equals_empty_string(self):
        """`{pattern: X}` and `{pattern: X, path: ""}` are semantically
        identical Glob calls and must hash to the same key."""
        k1 = tool_cache.canonical_key("Glob", {"pattern": "**/*.py"})
        k2 = tool_cache.canonical_key("Glob", {"pattern": "**/*.py", "path": ""})
        self.assertEqual(k1, k2)

    def test_glob_missing_path_equals_none(self):
        """`None` is how some callers send "no path" — same canonical form."""
        k1 = tool_cache.canonical_key("Glob", {"pattern": "**/*.py"})
        k2 = tool_cache.canonical_key("Glob", {"pattern": "**/*.py", "path": None})
        self.assertEqual(k1, k2)

    def test_glob_nonempty_path_still_distinct(self):
        """An explicit `path` is a real scoping signal and must NOT be
        folded away — the returned file set would differ."""
        k1 = tool_cache.canonical_key("Glob", {"pattern": "**/*.py"})
        k2 = tool_cache.canonical_key(
            "Glob", {"pattern": "**/*.py", "path": "src/mcp"}
        )
        self.assertNotEqual(k1, k2)

    def test_glob_search_root_is_absolute_and_system_wide(self):
        old_codex = os.environ.get("CODEX_PROJECT_DIR")
        old_claude = os.environ.get("CLAUDE_PROJECT_DIR")
        try:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
            root_a = tempfile.mkdtemp(prefix="glob_root_a_")
            root_b = tempfile.mkdtemp(prefix="glob_root_b_")
            abs_src = os.path.join(root_a, "src")

            os.environ["CODEX_PROJECT_DIR"] = root_a
            missing_a = tool_cache.canonical_key("Glob", {"pattern": "**/*.py"})
            rel_a = tool_cache.canonical_key("Glob", {"pattern": "**/*.py", "path": "src"})
            abs_a = tool_cache.canonical_key("Glob", {"pattern": "**/*.py", "path": abs_src})

            os.environ["CODEX_PROJECT_DIR"] = root_b
            missing_b = tool_cache.canonical_key("Glob", {"pattern": "**/*.py"})
            rel_b = tool_cache.canonical_key("Glob", {"pattern": "**/*.py", "path": "src"})
            abs_b = tool_cache.canonical_key("Glob", {"pattern": "**/*.py", "path": abs_src})
        finally:
            if old_codex is None:
                os.environ.pop("CODEX_PROJECT_DIR", None)
            else:
                os.environ["CODEX_PROJECT_DIR"] = old_codex
            if old_claude is None:
                os.environ.pop("CLAUDE_PROJECT_DIR", None)
            else:
                os.environ["CLAUDE_PROJECT_DIR"] = old_claude

        self.assertNotEqual(missing_a, missing_b)
        self.assertNotEqual(rel_a, rel_b)
        self.assertEqual(rel_a, abs_a)
        self.assertEqual(abs_a, abs_b)

    def test_glob_fold_guarded_to_glob_tool(self):
        """A non-Glob tool with an empty `path` must keep the key — the
        fold is Glob-specific per the B5 telemetry citation."""
        k1 = tool_cache.canonical_key("Other", {"pattern": "x"})
        k2 = tool_cache.canonical_key("Other", {"pattern": "x", "path": ""})
        # `path=""` is a real distinguishing arg for tools we don't know
        # about; we only strip it for Glob.
        self.assertNotEqual(k1, k2)

    def test_cache_dir_prefers_codex_tool_cache_env(self):
        with mock.patch.dict(os.environ, {
            "WIZARD_TOOL_CACHE_DIR": "",
            "CODEX_TOOL_CACHE_DIR": "/tmp/codex_cache",
            "CLAUDE_TOOL_CACHE_DIR": "/tmp/claude_cache",
        }, clear=False):
            p = tool_cache._resolve_default_cache_dir()
        self.assertEqual(str(p).replace("\\", "/"), "/tmp/codex_cache")

    def test_cache_dir_prefers_codex_default_when_codex_context(self):
        fake_home = Path(tempfile.mkdtemp(prefix="wizard_home_"))
        with mock.patch.object(tool_cache.Path, "home", return_value=fake_home):
            with mock.patch.dict(os.environ, {
                "WIZARD_TOOL_CACHE_DIR": "",
                "CODEX_TOOL_CACHE_DIR": "",
                "CLAUDE_TOOL_CACHE_DIR": "",
                "CODEX_PROJECT_DIR": "/tmp/project",
                "CLAUDE_PROJECT_DIR": "",
                "CODEX_HOME": "",
                "CODEX_SESSION_ID": "",
                "CLAUDE_SESSION_ID": "",
            }, clear=False):
                p = tool_cache._resolve_default_cache_dir()
        self.assertTrue(str(p).replace("\\", "/").endswith("/.codex/cache"))

    def test_default_cache_dir_reuses_existing_claude_db_before_codex_context(self):
        with tempfile.TemporaryDirectory(prefix="wizard_home_") as home:
            fake_home = Path(home)
            codex_cache = fake_home / ".codex" / "cache"
            claude_cache = fake_home / ".claude" / "cache"
            codex_cache.mkdir(parents=True)
            claude_cache.mkdir(parents=True)
            with sqlite3.connect(claude_cache / "tool_cache.sqlite") as conn:
                conn.execute("CREATE TABLE project_cache_state(project_dir TEXT PRIMARY KEY)")
                conn.execute("INSERT INTO project_cache_state(project_dir) VALUES ('repo')")
            with mock.patch.object(tool_cache.Path, "home", return_value=fake_home):
                with mock.patch.dict(os.environ, {
                    "WIZARD_TOOL_CACHE_DIR": "",
                    "CODEX_TOOL_CACHE_DIR": "",
                    "CLAUDE_TOOL_CACHE_DIR": "",
                    "CODEX_PROJECT_DIR": r"C:\tmp\proj",
                    "CLAUDE_PROJECT_DIR": "",
                    "CODEX_HOME": "",
                    "CODEX_SESSION_ID": "",
                    "CLAUDE_SESSION_ID": "",
                }, clear=False):
                    resolved = tool_cache._resolve_default_cache_dir()
        self.assertEqual(resolved, claude_cache)

    def test_default_cache_dir_respects_explicit_override(self):
        old = os.environ.get("WIZARD_TOOL_CACHE_DIR")
        try:
            os.environ["WIZARD_TOOL_CACHE_DIR"] = r"C:\tmp\custom-cache"
            resolved = tool_cache._resolve_default_cache_dir()
            self.assertEqual(str(resolved), r"C:\tmp\custom-cache")
        finally:
            if old is None:
                os.environ.pop("WIZARD_TOOL_CACHE_DIR", None)
            else:
                os.environ["WIZARD_TOOL_CACHE_DIR"] = old


class PutGetTests(unittest.TestCase):
    def setUp(self):
        # Fresh table per test.
        c = tool_cache._conn()
        c.execute("DELETE FROM tool_cache")
        c.execute("DELETE FROM cache_stats_daily")

    def test_put_then_get_same_key(self):
        key = tool_cache.canonical_key("Read", {"file_path": "/fake/a.txt"})
        tool_cache.put(key, "Read", '{"file_path":"/fake/a.txt"}',
                       "hello world", file_deps=None)
        hit = tool_cache.get(key)
        self.assertIsNotNone(hit)
        self.assertEqual(hit.output_text, "hello world")
        self.assertEqual(hit.hit_count, 1)

    def test_hit_count_increments(self):
        key = tool_cache.canonical_key("Read", {"file_path": "/fake/b.txt"})
        tool_cache.put(key, "Read", '{"file_path":"/fake/b.txt"}', "X")
        for _ in range(3):
            tool_cache.get(key)
        row = tool_cache._conn().execute(
            "SELECT hit_count FROM tool_cache WHERE key = ?", (key,)
        ).fetchone()
        self.assertEqual(row[0], 3)

    def test_miss_returns_none(self):
        self.assertIsNone(tool_cache.get("nonexistent-key-xxxxx"))

    def test_mtime_invalidation(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", delete=False
        ) as fh:
            fh.write("original")
            path = fh.name
        try:
            key = tool_cache.canonical_key("Read", {"file_path": path})
            tool_cache.put(key, "Read", json.dumps({"file_path": path}),
                           "cached-content", file_deps=[path])
            hit = tool_cache.get(key)
            self.assertIsNotNone(hit)
            time.sleep(0.05)
            # Change mtime AND size so either-or normalization still catches it.
            with open(path, "w") as fh:
                fh.write("changed!!")
            self.assertIsNone(tool_cache.get(key), "mtime/size change must invalidate")
        finally:
            os.unlink(path)

    def test_ttl_expiry(self):
        key = tool_cache.canonical_key("Bash", {"command": "git status"})
        tool_cache.put(key, "Bash", '{"command":"git status"}',
                       "clean", ttl=1)
        self.assertIsNotNone(tool_cache.get(key))
        time.sleep(1.1)
        self.assertIsNone(tool_cache.get(key))

    def test_missing_file_dep_evicts(self):
        fake_path = os.path.join(_TMP, "ghost.txt")
        # Create -> cache -> delete -> should miss next time.
        with open(fake_path, "w") as fh:
            fh.write("x")
        key = tool_cache.canonical_key("Read", {"file_path": fake_path})
        tool_cache.put(key, "Read", json.dumps({"file_path": fake_path}),
                       "cached", file_deps=[fake_path])
        self.assertIsNotNone(tool_cache.get(key))
        os.unlink(fake_path)
        self.assertIsNone(tool_cache.get(key))


class ProbeTests(unittest.TestCase):
    def setUp(self):
        c = tool_cache._conn()
        c.execute("DELETE FROM tool_cache")
        c.execute("DELETE FROM cache_stats_daily")
        c.execute("DELETE FROM cache_miss_reasons")

    def test_probe_existing_entry_does_not_increment_hits(self):
        key = tool_cache.canonical_key("Read", {"file_path": "/probe/existing.txt"})
        tool_cache.put(key, "Read", '{"file_path":"/probe/existing.txt"}', "payload")
        hit = tool_cache.probe(key, tool_name_hint="Read")
        self.assertIsNotNone(hit)
        row = tool_cache._conn().execute(
            "SELECT hit_count FROM tool_cache WHERE key = ?", (key,)
        ).fetchone()
        self.assertEqual(row[0], 0)
        self.assertEqual(tool_cache.stats()["hits"], 0)

    def test_probe_missing_entry_is_silent(self):
        self.assertIsNone(tool_cache.probe("missing-probe-key", tool_name_hint="Read"))
        self.assertEqual(tool_cache.stats()["misses"], 0)

    def test_count_hit_existing_entry_increments_hits_and_bytes_saved(self):
        key = tool_cache.canonical_key("Read", {"file_path": "/probe/count-hit.txt"})
        tool_cache.put(key, "Read", '{"file_path":"/probe/count-hit.txt"}', "payload")
        hit = tool_cache.count_hit(key, tool_name_hint="Read")
        self.assertIsNotNone(hit)
        row = tool_cache._conn().execute(
            "SELECT hit_count, bytes_out FROM tool_cache WHERE key = ?", (key,)
        ).fetchone()
        self.assertEqual(row[0], 1)
        stats = tool_cache.stats()
        self.assertEqual(stats["hits"], 1)
        self.assertEqual(stats["bytes_saved"], row[1])

    def test_count_hit_missing_entry_is_silent(self):
        self.assertIsNone(tool_cache.count_hit("missing-count-hit", tool_name_hint="Read"))
        stats = tool_cache.stats()
        self.assertEqual(stats["hits"], 0)
        self.assertEqual(stats["misses"], 0)


class StatsTests(unittest.TestCase):
    def setUp(self):
        c = tool_cache._conn()
        c.execute("DELETE FROM tool_cache")
        c.execute("DELETE FROM cache_stats_daily")

    def test_stats_reports_hits_and_misses(self):
        key = tool_cache.canonical_key("Read", {"file_path": "/s1"})
        tool_cache.put(key, "Read", '{"file_path":"/s1"}', "data-data")
        for _ in range(5):
            tool_cache.get(key)
        for _ in range(3):
            tool_cache.get("nonexistent")
        s = tool_cache.stats()
        self.assertGreaterEqual(s["hits"], 5)
        self.assertGreaterEqual(s["misses"], 3)
        self.assertGreater(s["bytes_saved"], 0)


class ClearTests(unittest.TestCase):
    def setUp(self):
        c = tool_cache._conn()
        c.execute("DELETE FROM tool_cache")

    def test_clear_by_tool_name(self):
        tool_cache.put(
            tool_cache.canonical_key("Read", {"file_path": "/a"}),
            "Read", "{}", "x",
        )
        tool_cache.put(
            tool_cache.canonical_key("Grep", {"pattern": "y"}),
            "Grep", "{}", "y",
        )
        r = tool_cache.clear(tool_name="Read")
        self.assertEqual(r["deleted"], 1)
        self.assertEqual(
            tool_cache._conn().execute("SELECT COUNT(*) FROM tool_cache").fetchone()[0],
            1,
        )

    def test_clear_older_than(self):
        key = tool_cache.canonical_key("X", {"a": 1})
        tool_cache.put(key, "X", "{}", "x")
        tool_cache._conn().execute(
            "UPDATE tool_cache SET created_at = ? WHERE key = ?",
            (time.time() - 86400 * 30, key),
        )
        r = tool_cache.clear(older_than_days=7)
        self.assertEqual(r["deleted"], 1)


class DecoratorTests(unittest.TestCase):
    def setUp(self):
        c = tool_cache._conn()
        c.execute("DELETE FROM tool_cache")

    def test_cached_decorator_memoizes(self):
        call_count = {"n": 0}

        @tool_cache.cached("testfn")
        def f(x, y):
            call_count["n"] += 1
            return {"sum": x + y}

        self.assertEqual(f(1, 2), {"sum": 3})
        self.assertEqual(f(1, 2), {"sum": 3})
        self.assertEqual(f(1, 2), {"sum": 3})
        self.assertEqual(call_count["n"], 1, "decorated fn should only run once")

    def test_cached_decorator_different_args(self):
        count = {"n": 0}

        @tool_cache.cached("multi")
        def g(a):
            count["n"] += 1
            return a * 2

        g(3)
        g(5)
        g(3)
        self.assertEqual(count["n"], 2)


class InvalidationTests(unittest.TestCase):
    def setUp(self):
        c = tool_cache._conn()
        c.execute("DELETE FROM tool_cache")
        c.execute("DELETE FROM cache_deps")
        c.execute("DELETE FROM cache_stats_daily")

    def _make_file(self, name: str, content: str = "x") -> str:
        p = os.path.join(_TMP, name)
        with open(p, "w") as fh:
            fh.write(content)
        return p

    def test_invalidate_by_path_hits_dependent_entry(self):
        path = self._make_file("invalidate_a.txt", "orig")
        key = tool_cache.canonical_key("Read", {"file_path": path})
        tool_cache.put(key, "Read", json.dumps({"file_path": path}),
                       "cached-body", file_deps=[path])
        self.assertIsNotNone(tool_cache.get(key))
        n = tool_cache.invalidate_by_path(path)
        self.assertEqual(n, 1, "should have deleted exactly one entry")
        self.assertIsNone(tool_cache.get(key))

    def test_invalidate_by_path_skips_unrelated(self):
        p1 = self._make_file("keep_me.txt")
        p2 = self._make_file("kill_me.txt")
        k1 = tool_cache.canonical_key("Read", {"file_path": p1})
        k2 = tool_cache.canonical_key("Read", {"file_path": p2})
        tool_cache.put(k1, "Read", "{}", "survivor", file_deps=[p1])
        tool_cache.put(k2, "Read", "{}", "casualty", file_deps=[p2])
        tool_cache.invalidate_by_path(p2)
        self.assertIsNotNone(tool_cache.get(k1), "unrelated entry must remain")
        self.assertIsNone(tool_cache.get(k2))

    def test_invalidate_by_path_normalizes_case_and_slashes(self):
        if sys.platform != "win32":
            self.skipTest("Windows path normalization only")
        path = self._make_file("case_test.txt")
        key = tool_cache.canonical_key("Read", {"file_path": path})
        tool_cache.put(key, "Read", "{}", "body", file_deps=[path])
        self.assertEqual(
            tool_cache.invalidate_by_path(path.replace("/", "\\").upper()),
            1,
            "differently-cased path must still invalidate",
        )

    def test_cache_deps_populated_and_cascade_deleted(self):
        path = self._make_file("dep_probe.txt")
        key = tool_cache.canonical_key("Read", {"file_path": path})
        tool_cache.put(key, "Read", "{}", "body", file_deps=[path])
        c = tool_cache._conn()
        rows = c.execute(
            "SELECT path FROM cache_deps WHERE cache_key = ?", (key,)
        ).fetchall()
        self.assertEqual(len(rows), 1, "cache_deps row should exist")
        c.execute("DELETE FROM tool_cache WHERE key = ?", (key,))
        rows = c.execute(
            "SELECT path FROM cache_deps WHERE cache_key = ?", (key,)
        ).fetchall()
        self.assertEqual(rows, [], "cascade trigger should have cleaned up cache_deps")

    def test_invalidate_by_project_drops_grep_glob_bash_only(self):
        project = os.path.join(_TMP, "proj_a")
        os.makedirs(project, exist_ok=True)
        # Read entry in the project — should survive.
        read_path = self._make_file("proj_a_read.txt")
        read_key = tool_cache.canonical_key("Read", {"file_path": read_path})
        tool_cache.put(read_key, "Read", "{}", "read-body",
                       file_deps=[read_path], project_dir=project)
        # Grep entry in the project — should die.
        grep_key = tool_cache.canonical_key(
            "Grep", {"pattern": "foo", "path": project})
        tool_cache.put(grep_key, "Grep", "{}", "grep-body",
                       file_deps=None, project_dir=project, ttl=300)
        # Bash entry — should die.
        bash_key = tool_cache.canonical_key(
            "Bash", {"command": "git status"})
        tool_cache.put(bash_key, "Bash", "{}", "bash-body",
                       project_dir=project, ttl=60)

        n = tool_cache.invalidate_by_project(project)
        self.assertEqual(n, 2)
        self.assertIsNotNone(tool_cache.get(read_key),
                             "Read entries must survive project-scoped invalidation")
        self.assertIsNone(tool_cache.get(grep_key))
        self.assertIsNone(tool_cache.get(bash_key))

    def test_put_updates_reverse_index_on_conflict(self):
        # First put with dep A.
        p1 = self._make_file("rewrite_dep_1.txt")
        p2 = self._make_file("rewrite_dep_2.txt")
        key = tool_cache.canonical_key("X", {"id": "rewrite"})
        tool_cache.put(key, "X", "{}", "v1", file_deps=[p1])
        # Second put with dep B — should replace, not append.
        tool_cache.put(key, "X", "{}", "v2", file_deps=[p2])
        c = tool_cache._conn()
        paths = {r[0] for r in c.execute(
            "SELECT path FROM cache_deps WHERE cache_key = ?", (key,)).fetchall()}
        self.assertEqual(len(paths), 1)
        self.assertIn(tool_cache._normalize_path(p2), paths)

    def test_stats_counts_invalidations(self):
        p = self._make_file("stats_inv.txt")
        key = tool_cache.canonical_key("Read", {"file_path": p})
        tool_cache.put(key, "Read", "{}", "body", file_deps=[p])
        tool_cache.invalidate_by_path(p)
        s = tool_cache.stats()
        self.assertGreaterEqual(s["invalidations"], 1)


class InspectTests(unittest.TestCase):
    def test_inspect_missing(self):
        r = tool_cache.inspect("Read", json.dumps({"file_path": "/does-not-exist-xxxx"}))
        self.assertFalse(r["exists"])

    def test_inspect_present(self):
        kwargs = {"file_path": "/present-xxxx"}
        key = tool_cache.canonical_key("Read", kwargs)
        tool_cache.put(key, "Read", json.dumps(kwargs), "blob")
        r = tool_cache.inspect("Read", json.dumps(kwargs))
        self.assertTrue(r["exists"])
        self.assertEqual(r["hit_count"], 0)


# ---------------------------------------------------------------------------
# Phase C — size-aware write policy
# ---------------------------------------------------------------------------

class HitProbScoreTests(unittest.TestCase):
    """hit_prob_score returns a Laplace-smoothed posterior over
    (tool_name, project_dir). Sits at the core of the size-aware write
    gate in posttool_cache_hook and directly controls whether large
    outputs survive the write."""

    def setUp(self):
        c = tool_cache._conn()
        c.execute("DELETE FROM tool_cache")
        c.execute("DELETE FROM cache_stats_daily")

    def test_unknown_tool_returns_prior(self):
        """Brand-new (tool, project) combo = 0 hits, 0 entries →
        posterior = α/(α+β) = 1/4 = 0.25. Sits exactly on the gate
        threshold so the first few big writes aren't blocked."""
        score = tool_cache.hit_prob_score("Nonexistent-Tool", project_dir="/tmp/fresh")
        self.assertAlmostEqual(score, 0.25, places=6)

    def test_prior_matches_threshold_exactly(self):
        """Regression guard: a fresh combo must hit the threshold
        with == and never be rejected by should_store."""
        score = tool_cache.hit_prob_score("Fresh-Tool")
        self.assertEqual(score, tool_cache._HIT_PROB_THRESHOLD)

    def test_entries_with_no_hits_drags_posterior_below_prior(self):
        """After inserting 10 entries that never hit, posterior falls
        below 0.25. This is exactly the population the size gate should
        start refusing oversized writes from."""
        for i in range(10):
            key = tool_cache.canonical_key("SpammyTool", {"pattern": f"p{i}"})
            tool_cache.put(
                key, "SpammyTool", json.dumps({"pattern": f"p{i}"}),
                "body" * 10, project_dir="/tmp/spammy",
            )
        score = tool_cache.hit_prob_score("SpammyTool", project_dir="/tmp/spammy")
        self.assertLess(score, tool_cache._HIT_PROB_THRESHOLD)

    def test_hits_drive_posterior_above_prior(self):
        """After some entries that do hit, posterior rises above 0.25
        → gate stays open for oversized writes. Exactly the intent of
        the Laplace prior: reward demonstrated reuse."""
        for i in range(3):
            key = tool_cache.canonical_key("HittyTool", {"pattern": f"q{i}"})
            tool_cache.put(
                key, "HittyTool", json.dumps({"pattern": f"q{i}"}),
                "body" * 10, project_dir="/tmp/hitty",
            )
            # Simulate some hits on each one
            for _ in range(5):
                tool_cache.get(key, tool_name_hint="HittyTool")
        score = tool_cache.hit_prob_score("HittyTool", project_dir="/tmp/hitty")
        self.assertGreater(score, tool_cache._HIT_PROB_THRESHOLD)

    def test_project_dir_scopes_score(self):
        """Same tool, different project: the spammy project's score
        must not drag the fresh project's score."""
        for i in range(10):
            key = tool_cache.canonical_key("T", {"x": i})
            tool_cache.put(
                key, "T", json.dumps({"x": i}), "body" * 10,
                project_dir="/tmp/bad_project",
            )
        bad = tool_cache.hit_prob_score("T", project_dir="/tmp/bad_project")
        fresh = tool_cache.hit_prob_score("T", project_dir="/tmp/untouched_project")
        self.assertLess(bad, tool_cache._HIT_PROB_THRESHOLD)
        self.assertAlmostEqual(fresh, 0.25, places=6)

    def test_test_trust_excluded_from_score(self):
        """Synthetic rows (source_trust='test') must NOT inflate the
        hit-prob posterior — only real production traffic counts."""
        for i in range(10):
            key = tool_cache.canonical_key("TestTrustTool", {"x": i})
            tool_cache.put(
                key, "TestTrustTool", json.dumps({"x": i}),
                "body" * 10, project_dir="/tmp/tt",
                source_trust="test",
            )
        score = tool_cache.hit_prob_score("TestTrustTool", project_dir="/tmp/tt")
        self.assertAlmostEqual(score, 0.25, places=6,
                               msg="test-trust rows must not move the posterior")


class ShouldStoreTests(unittest.TestCase):
    """Gate-level tests for the should_store() wrapper used by
    posttool_cache_hook. Small outputs always pass; oversized outputs
    only pass when hit_prob_score clears the threshold."""

    def setUp(self):
        c = tool_cache._conn()
        c.execute("DELETE FROM tool_cache")
        c.execute("DELETE FROM cache_stats_daily")

    def test_small_output_always_stored(self):
        """Under the 256 KB ceiling the gate never fires — even for a
        tool with a terrible hit rate."""
        # Pollute history for this tool
        for i in range(20):
            key = tool_cache.canonical_key("BadTool", {"x": i})
            tool_cache.put(
                key, "BadTool", json.dumps({"x": i}), "body" * 10,
                project_dir="/tmp/badproj",
            )
        allow, reason = tool_cache.should_store(
            "BadTool", bytes_out=100, project_dir="/tmp/badproj"
        )
        self.assertTrue(allow)
        self.assertEqual(reason, "under_ceiling")

    def test_oversize_new_tool_passes_at_prior(self):
        """A brand-new (tool, project) combo has score == 0.25 which
        is >= the 0.25 threshold. The first big write is allowed so
        evidence can accrue."""
        allow, reason = tool_cache.should_store(
            "NewTool",
            bytes_out=tool_cache._SIZE_CEILING_BYTES + 1,
            project_dir="/tmp/new",
        )
        self.assertTrue(allow, reason)
        self.assertIn("oversize_but_hit_prob", reason)

    def test_oversize_spammy_combo_blocked(self):
        """After 20 entries with 0 hits, posterior drops below 0.25
        and oversized writes get dropped. This is the exact behavior
        telemetry wants: protect the cache from tools that never reuse."""
        for i in range(20):
            key = tool_cache.canonical_key("SpamTool", {"x": i})
            tool_cache.put(
                key, "SpamTool", json.dumps({"x": i}),
                "body" * 10, project_dir="/tmp/spam",
            )
        allow, reason = tool_cache.should_store(
            "SpamTool",
            bytes_out=tool_cache._SIZE_CEILING_BYTES + 1,
            project_dir="/tmp/spam",
        )
        self.assertFalse(allow, reason)
        self.assertIn("oversize_low_hit_prob", reason)

    def test_oversize_hit_tool_passes(self):
        """A tool with accumulated hit evidence keeps its oversized
        writes — don't starve known-good tools."""
        for i in range(3):
            key = tool_cache.canonical_key("GoldTool", {"x": i})
            tool_cache.put(
                key, "GoldTool", json.dumps({"x": i}),
                "body" * 10, project_dir="/tmp/gold",
            )
            for _ in range(5):
                tool_cache.get(key, tool_name_hint="GoldTool")
        allow, reason = tool_cache.should_store(
            "GoldTool",
            bytes_out=tool_cache._SIZE_CEILING_BYTES + 1,
            project_dir="/tmp/gold",
        )
        self.assertTrue(allow, reason)
        self.assertIn("oversize_but_hit_prob", reason)

    def test_boundary_exactly_at_ceiling(self):
        """Size == _SIZE_CEILING_BYTES is allowed (inclusive upper
        bound). Only strictly-above triggers the gate — matches
        _read_content_hash's inclusive cap."""
        allow, reason = tool_cache.should_store(
            "BoundaryTool",
            bytes_out=tool_cache._SIZE_CEILING_BYTES,
            project_dir="/tmp/boundary",
        )
        self.assertTrue(allow)
        self.assertEqual(reason, "under_ceiling")


if __name__ == "__main__":
    unittest.main(verbosity=2)
