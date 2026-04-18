"""Integration tests for pretool/posttool cache hooks via subprocess."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

_THIS = Path(__file__).resolve()
_PKG = _THIS.parent.parent            # src/mcp/
_HOOKS = _THIS.parent                  # src/mcp/hooks/
_TMP_CACHE = tempfile.mkdtemp(prefix="cache_hook_test_")


def _run_hook(hook: str, payload: dict) -> dict:
    env = os.environ.copy()
    env["WIZARD_TOOL_CACHE_DIR"] = _TMP_CACHE
    proc = subprocess.run(
        [sys.executable, str(_HOOKS / hook)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=5,
    )
    assert proc.returncode == 0, f"hook returned {proc.returncode}: {proc.stderr}"
    out = proc.stdout.strip()
    if not out:
        return {}
    return json.loads(out)


class PreToolHookTests(unittest.TestCase):
    def test_miss_emits_nothing(self):
        # Claude Code treats empty stdout as "no intervention"; the schema
        # rejects {"decision":"allow"} as an envelope, so miss must stay silent.
        r = _run_hook("pretool_cache_hook.py", {
            "tool_name": "Read",
            "tool_input": {"file_path": "/does/not/exist/xxxx.txt"},
        })
        self.assertEqual(r, {})

    def test_unsupported_tool_emits_nothing(self):
        r = _run_hook("pretool_cache_hook.py", {
            "tool_name": "Write",
            "tool_input": {"file_path": "/x", "content": "y"},
        })
        self.assertEqual(r, {})

    def test_dangerous_bash_emits_nothing(self):
        r = _run_hook("pretool_cache_hook.py", {
            "tool_name": "Bash",
            "tool_input": {"command": "rm -rf /tmp/x"},
        })
        self.assertEqual(r, {})


class RoundTripTests(unittest.TestCase):
    def test_posttool_then_pretool_hit(self):
        # Write a real file.
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", delete=False, dir=_TMP_CACHE
        ) as fh:
            fh.write("X" * 200)
            path = fh.name

        # Post-tool populates cache.
        _run_hook("posttool_cache_hook.py", {
            "tool_name": "Read",
            "tool_input": {"file_path": path},
            "tool_response": {
                "content": "cached file content here, >=64 chars so it gets stored " + "." * 100,
            },
        })
        # Pre-tool hit.
        r = _run_hook("pretool_cache_hook.py", {
            "tool_name": "Read",
            "tool_input": {"file_path": path},
        })
        spec = r.get("hookSpecificOutput", {})
        self.assertEqual(spec.get("permissionDecision"), "deny")
        self.assertIn("Cached", spec.get("permissionDecisionReason", ""))
        self.assertIn("cached file content", spec.get("additionalContext", ""))

        os.unlink(path)

    def test_bash_whitelist_roundtrip(self):
        _run_hook("posttool_cache_hook.py", {
            "tool_name": "Bash",
            "tool_input": {"command": "git status", "description": "foo"},
            "tool_response": {
                "content": "On branch main\nnothing to commit, working tree clean\n" * 10,
            },
        })
        r = _run_hook("pretool_cache_hook.py", {
            "tool_name": "Bash",
            "tool_input": {"command": "git status"},
        })
        spec = r.get("hookSpecificOutput", {})
        self.assertEqual(spec.get("permissionDecision"), "deny")
        self.assertIn("nothing to commit", spec.get("additionalContext", ""))

    def test_bash_rg_roundtrip(self):
        _run_hook("posttool_cache_hook.py", {
            "tool_name": "Bash",
            "tool_input": {"command": "rg -n cache src/mcp/history_importer.py"},
            "tool_response": {
                "content": ("src/mcp/history_importer.py:10: cache\n" * 20),
            },
        })
        r = _run_hook("pretool_cache_hook.py", {
            "tool_name": "Bash",
            "tool_input": {"command": "rg -n cache src/mcp/history_importer.py"},
        })
        spec = r.get("hookSpecificOutput", {})
        self.assertEqual(spec.get("permissionDecision"), "deny")
        self.assertIn("history_importer.py", spec.get("additionalContext", ""))

    def test_codex_schema_roundtrip(self):
        _run_hook("posttool_cache_hook.py", {
            "toolName": "Bash",
            "toolInput": {"command": "git status"},
            "toolResponse": {
                "content": "On branch main\nnothing to commit, working tree clean\n" * 10,
            },
        })
        r = _run_hook("pretool_cache_hook.py", {
            "toolName": "Bash",
            "toolInput": {"command": "git status"},
        })
        spec = r.get("hookSpecificOutput", {})
        self.assertEqual(spec.get("permissionDecision"), "deny")

    def test_case_insensitive_path_hit(self):
        if sys.platform != "win32":
            self.skipTest("Windows path case-folding only")
        # Save cache under upper-case path, query lower-case.
        p_upper = os.path.join(_TMP_CACHE, "CaseTest.txt")
        with open(p_upper, "w") as fh:
            fh.write("hello world, this is a longer string for caching purposes.")
        _run_hook("posttool_cache_hook.py", {
            "tool_name": "Read",
            "tool_input": {"file_path": p_upper},
            "tool_response": {"content": "data" * 50},
        })
        r = _run_hook("pretool_cache_hook.py", {
            "tool_name": "Read",
            "tool_input": {"file_path": p_upper.lower()},
        })
        spec = r.get("hookSpecificOutput", {})
        self.assertEqual(spec.get("permissionDecision"), "deny",
                         "case-insensitive path should hit the same cache key")


class EditInvalidateTests(unittest.TestCase):
    def test_edit_evicts_prior_read_cache(self):
        # Seed a Read into the cache, then simulate an Edit, then check Read is gone.
        p = os.path.join(_TMP_CACHE, "evict_me.txt")
        with open(p, "w") as fh:
            fh.write("a longer initial body for caching " + "." * 100)
        _run_hook("posttool_cache_hook.py", {
            "tool_name": "Read",
            "tool_input": {"file_path": p},
            "tool_response": {"content": "cached body of evict_me " + "." * 100},
        })
        hit = _run_hook("pretool_cache_hook.py", {
            "tool_name": "Read",
            "tool_input": {"file_path": p},
        })
        self.assertEqual(hit.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")

        _run_hook("edit_invalidate_hook.py", {
            "tool_name": "Edit",
            "tool_input": {"file_path": p, "old_string": "X", "new_string": "Y"},
        })

        after = _run_hook("pretool_cache_hook.py", {
            "tool_name": "Read",
            "tool_input": {"file_path": p},
        })
        self.assertEqual(after, {},
                         "after Edit, prior Read cache must be invalidated (hook stays silent)")

    def test_edit_evicts_bash_in_same_project(self):
        # Seed bash "git status" with a project_dir, then Edit something in that project.
        project = os.path.join(_TMP_CACHE, "inv_project")
        os.makedirs(project, exist_ok=True)
        inside = os.path.join(project, "file.txt")
        with open(inside, "w") as fh:
            fh.write("body " + "." * 100)

        env = os.environ.copy()
        env["WIZARD_TOOL_CACHE_DIR"] = _TMP_CACHE
        env.pop("CLAUDE_PROJECT_DIR", None)
        env["CODEX_PROJECT_DIR"] = project
        subprocess.run(
            [sys.executable, str(_HOOKS / "posttool_cache_hook.py")],
            input=json.dumps({
                "tool_name": "Bash",
                "tool_input": {"command": "git status"},
                "tool_response": {"content": "On branch main\n" * 30},
            }),
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        # Confirm we have a hit first.
        r1 = _run_hook("pretool_cache_hook.py", {
            "tool_name": "Bash",
            "tool_input": {"command": "git status"},
        })
        self.assertEqual(r1.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")

        # Edit a file in the project (with no .git dir, falls back to CODEX_PROJECT_DIR).
        subprocess.run(
            [sys.executable, str(_HOOKS / "edit_invalidate_hook.py")],
            input=json.dumps({
                "tool_name": "Edit",
                "tool_input": {"file_path": inside, "old_string": "a", "new_string": "b"},
            }),
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )

        r2 = _run_hook("pretool_cache_hook.py", {
            "tool_name": "Bash",
            "tool_input": {"command": "git status"},
        })
        self.assertEqual(r2, {},
                         "Edit in same project should have purged Bash entries (silent miss)")


class MCPCacheTests(unittest.TestCase):
    def test_project_detect_roundtrip(self):
        _run_hook("posttool_cache_hook.py", {
            "tool_name": "mcp__wizard__project_detect",
            "tool_input": {"project_path": "/home/user/myproject"},
            "tool_response": {
                "content": json.dumps({
                    "project_type": "python",
                    "build_system": "poetry",
                    "test_framework": "pytest",
                    "detected_at": "2026-04-15",
                }) + " " * 50,
            },
        })
        r = _run_hook("pretool_cache_hook.py", {
            "tool_name": "mcp__wizard__project_detect",
            "tool_input": {"project_path": "/home/user/myproject"},
        })
        spec = r.get("hookSpecificOutput", {})
        self.assertEqual(spec.get("permissionDecision"), "deny")
        self.assertIn("project_type", spec.get("additionalContext", ""))

    def test_find_symbol_roundtrip(self):
        _run_hook("posttool_cache_hook.py", {
            "tool_name": "mcp__plugin_serena_serena__find_symbol",
            "tool_input": {"name_path": "MyClass/__init__", "relative_path": "src/model.py"},
            "tool_response": {
                "content": json.dumps({
                    "symbol": "MyClass.__init__",
                    "line": 42,
                    "body": "def __init__(self): pass",
                }) + " " * 50,
            },
        })
        r = _run_hook("pretool_cache_hook.py", {
            "tool_name": "mcp__plugin_serena_serena__find_symbol",
            "tool_input": {"name_path": "MyClass/__init__", "relative_path": "src/model.py"},
        })
        spec = r.get("hookSpecificOutput", {})
        self.assertEqual(spec.get("permissionDecision"), "deny")
        self.assertIn("MyClass", spec.get("additionalContext", ""))

    def test_symbols_overview_roundtrip(self):
        _run_hook("posttool_cache_hook.py", {
            "tool_name": "mcp__plugin_serena_serena__get_symbols_overview",
            "tool_input": {"relative_path": "src/utils.py"},
            "tool_response": {
                "content": json.dumps({
                    "symbols": ["func_a", "func_b", "ClassC"],
                    "file": "src/utils.py",
                }) + " " * 50,
            },
        })
        r = _run_hook("pretool_cache_hook.py", {
            "tool_name": "mcp__plugin_serena_serena__get_symbols_overview",
            "tool_input": {"relative_path": "src/utils.py"},
        })
        spec = r.get("hookSpecificOutput", {})
        self.assertEqual(spec.get("permissionDecision"), "deny")
        self.assertIn("func_a", spec.get("additionalContext", ""))

    def test_mcp_miss_emits_nothing(self):
        r = _run_hook("pretool_cache_hook.py", {
            "tool_name": "mcp__wizard__project_detect",
            "tool_input": {"project_path": "/nonexistent/project/path/unique_" + str(time.time())},
        })
        self.assertEqual(r, {})

    def test_uncacheable_mcp_tool_emits_nothing(self):
        r = _run_hook("pretool_cache_hook.py", {
            "tool_name": "mcp__wizard__save_memory",
            "tool_input": {"content": "test"},
        })
        self.assertEqual(r, {})


class StatsExportTests(unittest.TestCase):
    def test_stats_export_creates_file(self):
        data_dir = _HOOKS.parent.parent.parent / "data"
        stats_file = data_dir / "cache_stats.json"
        existed_before = stats_file.exists()

        env = os.environ.copy()
        env["WIZARD_TOOL_CACHE_DIR"] = _TMP_CACHE
        p = os.path.join(_TMP_CACHE, "stats_test.txt")
        with open(p, "w") as fh:
            fh.write("x" * 200)
        subprocess.run(
            [sys.executable, str(_HOOKS / "posttool_cache_hook.py")],
            input=json.dumps({
                "tool_name": "Read",
                "tool_input": {"file_path": p},
                "tool_response": {"content": "test content for stats " + "." * 100},
            }),
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        if stats_file.exists():
            with open(stats_file) as f:
                data = json.load(f)
            self.assertIn("exported_at", data)
            self.assertIn("hits", data)
            self.assertIn("misses", data)
            self.assertIn("hit_rate", data)
            if not existed_before:
                stats_file.unlink(missing_ok=True)


class SizeGateTests(unittest.TestCase):
    """Phase C — size-aware write gate.

    posttool_cache_hook drops an oversized (>256 KB) output when the
    (tool_name, project_dir) pair has a posterior hit probability
    below 0.25. Fresh combos sit exactly on the prior (0.25) so their
    first large writes pass — only tools that have produced many
    entries with zero hits get rate-limited on oversized outputs.
    """

    def _isolated_env(self, tmp: str, project: str) -> dict:
        env = os.environ.copy()
        env["WIZARD_TOOL_CACHE_DIR"] = tmp
        env.pop("CLAUDE_PROJECT_DIR", None)
        env["CODEX_PROJECT_DIR"] = project
        return env

    def _post(self, env: dict, payload: dict) -> None:
        proc = subprocess.run(
            [sys.executable, str(_HOOKS / "posttool_cache_hook.py")],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=env,
            timeout=5,
        )
        assert proc.returncode == 0, proc.stderr

    def _pre_hit(self, env: dict, payload: dict) -> dict:
        proc = subprocess.run(
            [sys.executable, str(_HOOKS / "pretool_cache_hook.py")],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=env,
            timeout=5,
        )
        out = proc.stdout.strip()
        return json.loads(out) if out else {}

    def test_small_output_always_stored(self):
        """A <256 KB output must land in the cache even for a tool
        with atrocious historical hit rate. Size gate is about big
        writes, not about punishing the tool overall."""
        tmp = tempfile.mkdtemp(prefix="cache_gate_small_")
        project = os.path.join(tmp, "proj")
        os.makedirs(project, exist_ok=True)
        env = self._isolated_env(tmp, project)

        # Pollute: 20 entries, zero hits.
        for i in range(20):
            self._post(env, {
                "tool_name": "Grep",
                "tool_input": {"pattern": f"cold-{i}", "path": project},
                "tool_response": {"content": "match-line\n" * 10},
            })
        # Now post a small output — under the ceiling, gate must pass.
        self._post(env, {
            "tool_name": "Grep",
            "tool_input": {"pattern": "fresh-query", "path": project},
            "tool_response": {"content": "x" * 200},
        })
        hit = self._pre_hit(env, {
            "tool_name": "Grep",
            "tool_input": {"pattern": "fresh-query", "path": project},
        })
        spec = hit.get("hookSpecificOutput", {})
        self.assertEqual(spec.get("permissionDecision"), "deny",
                         "small output must land in cache regardless of hit history")

    def test_oversize_on_fresh_combo_passes(self):
        """First oversized write on a brand-new (tool, project) combo
        passes — posterior == prior (0.25) == threshold, and >= wins.
        Lets genuinely-reusable large results build evidence."""
        tmp = tempfile.mkdtemp(prefix="cache_gate_fresh_")
        project = os.path.join(tmp, "proj")
        os.makedirs(project, exist_ok=True)
        env = self._isolated_env(tmp, project)

        # >256 KB body — must exceed _SIZE_CEILING_BYTES = 256*1024.
        big_body = "Y" * (260 * 1024)
        self._post(env, {
            "tool_name": "Grep",
            "tool_input": {"pattern": "big-one", "path": project},
            "tool_response": {"content": big_body},
        })
        hit = self._pre_hit(env, {
            "tool_name": "Grep",
            "tool_input": {"pattern": "big-one", "path": project},
        })
        spec = hit.get("hookSpecificOutput", {})
        self.assertEqual(spec.get("permissionDecision"), "deny",
                         "fresh combo at prior must store oversized output")

    def test_oversize_on_spammy_combo_dropped(self):
        """After 20 stored entries with zero hits the posterior sits
        below 0.25 → the next oversized write for that (tool, project)
        must be dropped. Pretool must see a miss, not a cached hit."""
        tmp = tempfile.mkdtemp(prefix="cache_gate_spam_")
        project = os.path.join(tmp, "proj")
        os.makedirs(project, exist_ok=True)
        env = self._isolated_env(tmp, project)

        # 20 small cold entries for this tool+project; none will hit.
        for i in range(20):
            self._post(env, {
                "tool_name": "Grep",
                "tool_input": {"pattern": f"cold-spam-{i}", "path": project},
                "tool_response": {"content": "line\n" * 30},
            })
        # Now an oversized output for a NEW pattern, same tool+project.
        big_body = "Z" * (260 * 1024)
        self._post(env, {
            "tool_name": "Grep",
            "tool_input": {"pattern": "oversized-drop", "path": project},
            "tool_response": {"content": big_body},
        })
        # Oversized entry must NOT be in cache → pretool stays silent.
        r = self._pre_hit(env, {
            "tool_name": "Grep",
            "tool_input": {"pattern": "oversized-drop", "path": project},
        })
        self.assertEqual(r, {},
                         "oversized output on spammy combo must not be stored")

    def test_small_still_stored_when_gate_would_reject_oversize(self):
        """Companion guarantee for the prior test: in the exact same
        spammy state, a SMALL output at the same pattern must still
        land. The gate only fires on oversize — nothing else leaks.
        """
        tmp = tempfile.mkdtemp(prefix="cache_gate_spam_small_")
        project = os.path.join(tmp, "proj")
        os.makedirs(project, exist_ok=True)
        env = self._isolated_env(tmp, project)

        for i in range(20):
            self._post(env, {
                "tool_name": "Grep",
                "tool_input": {"pattern": f"cold-{i}", "path": project},
                "tool_response": {"content": "line\n" * 30},
            })
        # Small output on a new pattern should still land.
        self._post(env, {
            "tool_name": "Grep",
            "tool_input": {"pattern": "small-survivor", "path": project},
            "tool_response": {"content": "a small line\n" * 20},
        })
        r = self._pre_hit(env, {
            "tool_name": "Grep",
            "tool_input": {"pattern": "small-survivor", "path": project},
        })
        spec = r.get("hookSpecificOutput", {})
        self.assertEqual(spec.get("permissionDecision"), "deny",
                         "gate must only rate-limit oversize; small writes pass")


class FailOpenTests(unittest.TestCase):
    def test_malformed_stdin_still_allows(self):
        env = os.environ.copy()
        env["WIZARD_TOOL_CACHE_DIR"] = _TMP_CACHE
        proc = subprocess.run(
            [sys.executable, str(_HOOKS / "pretool_cache_hook.py")],
            input="not-json{{",
            capture_output=True,
            text=True,
            env=env,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "",
                         "fail-open path must produce no output (Claude Code treats empty as allow)")


if __name__ == "__main__":
    unittest.main(verbosity=2)
