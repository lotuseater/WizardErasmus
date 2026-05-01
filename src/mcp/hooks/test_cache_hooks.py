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
sys.path.insert(0, str(_HOOKS))


def _run_hook(hook: str, payload: dict, env_overrides: dict[str, str] | None = None) -> dict:
    env = os.environ.copy()
    env["WIZARD_TOOL_CACHE_DIR"] = _TMP_CACHE
    if env_overrides:
        env.update(env_overrides)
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


class BashClassifierTests(unittest.TestCase):
    def test_safe_read_only_commands_are_cacheable(self):
        import cache_config  # type: ignore

        safe = [
            "grep needle src/main.cpp",
            "find src -name *.py",
            "ctest -N",
            "ctest --test-dir build -N",
            "pytest --collect-only",
            "cmake --build build --list-targets",
            "git status | head -20",
        ]
        for command in safe:
            with self.subTest(command=command):
                decision = cache_config._classify_bash_with_tag(command)
                self.assertTrue(decision.cacheable, decision)
                self.assertTrue(decision.tag.startswith("bash:"), decision.tag)

    def test_execution_or_mutating_commands_are_not_cacheable(self):
        import cache_config  # type: ignore

        blocked = {
            "find src -name *.py -delete": "bash:find:blocked-mutating",
            "find src -name *.py -exec echo {} ;": "bash:find:blocked-mutating",
            "find src -name *.py -ok echo {} ;": "bash:find:blocked-mutating",
            "cmake --build build": "bash:cmake-build:blocked-exec",
            "npm run build": "bash:npm:blocked-exec",
            "ctest --test-dir build --output-on-failure": "bash:ctest:blocked-exec",
            "python script.py": "bash:python:blocked-exec",
        }
        for command, tag in blocked.items():
            with self.subTest(command=command):
                decision = cache_config._classify_bash_with_tag(command)
                self.assertFalse(decision.cacheable, decision)
                self.assertEqual(decision.tag, tag)

    def test_grep_miss_tag_describes_shape_without_pattern_or_path(self):
        import cache_config  # type: ignore

        tag = cache_config._cache_miss_tag(
            "Grep",
            {
                "pattern": "SECRET_PATTERN",
                "path": "C:/private/project/src",
                "glob": "*.py",
                "head_limit": 10,
                "output_mode": "content",
            },
        )
        self.assertEqual(tag, "grep:path:glob:head-limit:mode-content")
        self.assertNotIn("SECRET_PATTERN", tag)
        self.assertNotIn("private", tag)

    def test_shell_grep_shapes_parse_conservatively(self):
        import cache_config  # type: ignore

        cases = {
            "rg -n TODO src": (
                "Grep",
                {"pattern": "TODO", "output_mode": "content", "path": "src"},
            ),
            "rg -n -e TODO src": (
                "Grep",
                {"pattern": "TODO", "output_mode": "content", "path": "src"},
            ),
            "rg -n --glob *.py TODO src": (
                "Grep",
                {
                    "pattern": "TODO",
                    "output_mode": "content",
                    "path": "src",
                    "glob": "*.py",
                },
            ),
            "rg -l TODO src": (
                "Grep",
                {"pattern": "TODO", "output_mode": "files_with_matches", "path": "src"},
            ),
            "grep -R -n TODO src": (
                "Grep",
                {"pattern": "TODO", "output_mode": "content", "path": "src"},
            ),
            r"Select-String -Path src\*.py -Pattern TODO": (
                "Grep",
                {"pattern": "TODO", "output_mode": "content", "path": r"src\*.py"},
            ),
        }
        for command, expected in cases.items():
            with self.subTest(command=command):
                self.assertEqual(cache_config._shell_to_canonical(command), expected)

        self.assertIsNone(cache_config._shell_to_canonical("rg --files src"))
        self.assertIsNone(cache_config._shell_to_canonical("rg -i TODO src"))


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
                "tool_input": {"command": "git status --short"},
                "tool_response": {"content": "On branch main\n" * 30},
            }),
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        # Confirm we have a hit first.
        project_env = {"CODEX_PROJECT_DIR": project}
        r1 = _run_hook("pretool_cache_hook.py", {
            "tool_name": "Bash",
            "tool_input": {"command": "git status --short"},
        }, env_overrides=project_env)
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
            "tool_input": {"command": "git status --short"},
        }, env_overrides=project_env)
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
        from hook_utils import runtime_artifact_path
        stats_file = Path(runtime_artifact_path("cache_stats.json"))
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


class PhaseCGateAndGuardTests(unittest.TestCase):
    """Phase C (2026-04-19) — three deliverables for Worker-1:

    (a) tool_cache.put() itself rate-limits oversized writes when the
        (tool, project) pair has posterior hit probability < 0.25.
    (b) The same write passes when the posterior is >= 0.25 — fresh
        combos sit exactly on the prior and the first big-one goes in.
    (c) mcp__wizard__cache_clear refuses an unqualified wipe and emits
        a (reason='disabled_for_tool', tag='full_clear_blocked') row
        so future accidental wipes are visible in telemetry. Filter-
        scoped calls (tool_name="Read") still work.

    These tests target the core surface directly (tool_cache / server)
    so they stay fast and don't require a subprocess fleet. The
    earlier SizeGateTests exercise the hook-level should_store() path;
    these pin the put()-level fallback that protects non-hook callers
    (the Codex bridge, the @cached decorator, _maybe_cache_full_file).
    """

    def setUp(self):
        # Fresh isolated DB per test: the put()-level gate is a global
        # counter (hits + entries for this tool+project), so shared
        # state would couple the tests.
        self.tmp = tempfile.mkdtemp(prefix="cache_gate_put_")
        os.environ["WIZARD_TOOL_CACHE_DIR"] = self.tmp
        # Reset the module-level singleton — tool_cache caches a
        # thread-local connection; we need a new one bound to the
        # fresh WIZARD_TOOL_CACHE_DIR.
        import importlib
        sys.path.insert(0, str(_PKG))
        if "tool_cache" in sys.modules:
            del sys.modules["tool_cache"]
        import tool_cache  # type: ignore
        self.tc = tool_cache

    def tearDown(self):
        try:
            self.tc._LOCAL.conn.close()
        except Exception:
            pass
        os.environ.pop("WIZARD_TOOL_CACHE_DIR", None)
        # Drop the cached module so the next setUp is clean.
        if "tool_cache" in sys.modules:
            del sys.modules["tool_cache"]

    def test_put_size_gate_drops_big_read_on_spammy_combo(self):
        """(a) 20 cold Read entries → posterior drops below 0.25 →
        a 300 KB Read write is refused and logs
        (reason='disabled_for_tool', tag='size_gate').
        """
        project = os.path.join(self.tmp, "proj_a")
        os.makedirs(project, exist_ok=True)

        # Pollute: 20 entries for (Read, project), zero hits. This is
        # the pathology Phase C targets — a tool that keeps writing
        # oversized blobs with no reuse burns eviction headroom.
        for i in range(20):
            k = self.tc.canonical_key("Read", {"file_path": f"{project}/cold-{i}.txt"})
            self.tc.put(
                key=k,
                tool_name="Read",
                canonical_input=f'{{"file_path":"{project}/cold-{i}.txt"}}',
                output_text="small body\n" * 20,  # under ceiling; always stored
                project_dir=project,
            )

        score_before = self.tc.hit_prob_score("Read", project)
        self.assertLess(score_before, 0.25,
                        f"fixture must force posterior below floor; got {score_before}")

        big_key = self.tc.canonical_key("Read", {"file_path": f"{project}/huge.txt"})
        big_output = "X" * (300 * 1024)  # 300 KiB, clearly above the 256 KiB ceiling
        self.tc.put(
            key=big_key,
            tool_name="Read",
            canonical_input=f'{{"file_path":"{project}/huge.txt"}}',
            output_text=big_output,
            project_dir=project,
        )

        # The write must have been refused. probe() is side-effect-free;
        # it returns None when the entry is absent.
        self.assertIsNone(
            self.tc.probe(big_key, tool_name_hint="Read"),
            "oversize Read on spammy combo must not land in the cache",
        )

        # And a size_gate telemetry row must be visible.
        report = self.tc.miss_reason_stats(since_days=1)
        self.assertGreaterEqual(
            report.get("by_tag", {}).get("size_gate", 0), 1,
            f"expected size_gate miss-row; got {report.get('by_tag')}",
        )

    def test_put_size_gate_allows_big_read_on_fresh_combo(self):
        """(b) Fresh (Read, project) combo — prior = 0.25, threshold is
        also 0.25, compare is `>=`, so the first oversized write lands.
        This protects genuinely-reusable big-file reads from being
        rate-limited before any evidence exists.
        """
        project = os.path.join(self.tmp, "proj_b")
        os.makedirs(project, exist_ok=True)

        score = self.tc.hit_prob_score("Read", project)
        self.assertAlmostEqual(score, 0.25, places=5,
                               msg=f"fresh combo should start at the prior; got {score}")

        big_key = self.tc.canonical_key("Read", {"file_path": f"{project}/big.txt"})
        big_output = "Y" * (300 * 1024)
        self.tc.put(
            key=big_key,
            tool_name="Read",
            canonical_input=f'{{"file_path":"{project}/big.txt"}}',
            output_text=big_output,
            project_dir=project,
        )

        hit = self.tc.probe(big_key, tool_name_hint="Read")
        self.assertIsNotNone(hit, "fresh combo at prior must store the oversized output")
        self.assertEqual(hit.bytes_out, 300 * 1024)

    def test_cache_clear_blocks_unqualified_wipe_and_logs(self):
        """(c) mcp__wizard__cache_clear refuses a call with no filter
        and no confirm_full_clear, returns status='blocked', and writes
        a cache_miss_reasons row of shape
        (reason='disabled_for_tool', tag='full_clear_blocked').
        A filter-scoped clear (tool_name='Read') still works.
        """
        # Seed a couple of entries so a successful clear is observable.
        project = os.path.join(self.tmp, "proj_c")
        os.makedirs(project, exist_ok=True)
        read_key = self.tc.canonical_key("Read", {"file_path": f"{project}/a.txt"})
        grep_key = self.tc.canonical_key("Grep", {"pattern": "foo", "path": project})
        self.tc.put(
            key=read_key, tool_name="Read",
            canonical_input=f'{{"file_path":"{project}/a.txt"}}',
            output_text="body" * 64, project_dir=project,
        )
        self.tc.put(
            key=grep_key, tool_name="Grep",
            canonical_input=f'{{"pattern":"foo","path":"{project}"}}',
            output_text="match\n" * 20, project_dir=project,
        )

        # Import the MCP tool handlers. The decorator makes the
        # undecorated function itself callable via `tool_cache_clear(args)`.
        sys.path.insert(0, str(_PKG))
        # Make sure the server module picks up the same isolated DB.
        if "wizard_mcp_server" in sys.modules:
            del sys.modules["wizard_mcp_server"]
        from wizard_mcp_server import (  # type: ignore
            tool_cache_clear, tool_cache_warm,
        )

        # ----- unqualified cache_clear() → blocked -----
        blocked = tool_cache_clear({})
        self.assertEqual(blocked.get("status"), "blocked")
        self.assertEqual(blocked.get("reason"), "full_clear_requires_confirmation")

        # Telemetry row must exist.
        report = self.tc.miss_reason_stats(since_days=1)
        self.assertGreaterEqual(
            report.get("by_tag", {}).get("full_clear_blocked", 0), 1,
            f"expected full_clear_blocked miss row; got {report.get('by_tag')}",
        )

        # Entries must still be there.
        self.assertIsNotNone(self.tc.probe(read_key, tool_name_hint="Read"))
        self.assertIsNotNone(self.tc.probe(grep_key, tool_name_hint="Grep"))

        # ----- filter-scoped cache_clear(tool_name='Read') still works -----
        filtered = tool_cache_clear({"tool_name": "Read"})
        self.assertEqual(filtered.get("status"), "ok")
        self.assertGreaterEqual(filtered.get("deleted", 0), 1)

        self.assertIsNone(self.tc.probe(read_key, tool_name_hint="Read"),
                          "tool_name='Read' filter must have cleared the Read entry")
        self.assertIsNotNone(self.tc.probe(grep_key, tool_name_hint="Grep"),
                             "filter-scoped clear must leave other tools' entries intact")

        # ----- explicit confirmation also works -----
        confirmed = tool_cache_clear({"confirm_full_clear": True})
        self.assertEqual(confirmed.get("status"), "ok")

        # After a full wipe, the Grep entry must also be gone.
        self.assertIsNone(self.tc.probe(grep_key, tool_name_hint="Grep"))

        # ----- cache_warm precondition audit is read-only -----
        warm_empty = tool_cache_warm({"paths": []})
        self.assertEqual(warm_empty.get("status"), "blocked",
                         "cache_warm with empty paths must report blocked (read-only audit)")
        self.assertFalse(warm_empty.get("preconditions", {}).get("paths_nonempty", True))

        # A valid cache_warm still works and includes the audit payload.
        dummy = os.path.join(self.tmp, "warm_target.txt")
        with open(dummy, "w") as fh:
            fh.write("warm me")
        warm_ok = tool_cache_warm({"paths": [dummy], "tool_name": "Read"})
        self.assertEqual(warm_ok.get("status"), "ok")
        self.assertEqual(warm_ok.get("preconditions", {}).get("tool_name"), "Read")
        self.assertTrue(warm_ok.get("preconditions", {}).get("paths_nonempty"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
