"""Tests for the first_moves predictor + hook + DB + corpus miner.

Layered: pure functions first (predictor, db), then subprocess hook
integration, finally the corpus miner against a synthetic transcript.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_SRC = _REPO / "src" / "mcp"
_HOOKS = _SRC / "hooks"
_SCRIPTS = _REPO / "scripts"

# Make src/mcp importable for the in-process tests.
sys.path.insert(0, str(_SRC))

import move_predictor  # type: ignore  # noqa: E402
import first_moves_db  # type: ignore  # noqa: E402


# ---------------------------------------------------------------------------
# move_predictor — pure-function tests
# ---------------------------------------------------------------------------

class PredictorTests(unittest.TestCase):
    def test_classify_intent_explore(self):
        self.assertEqual(
            move_predictor.classify_intent("please study repos in /a and /b"),
            "explore",
        )

    def test_classify_intent_fix(self):
        self.assertEqual(
            move_predictor.classify_intent("fix the bug in foo"),
            "fix",
        )

    def test_classify_intent_commit(self):
        self.assertEqual(
            move_predictor.classify_intent("commit and push these changes"),
            "commit",
        )

    def test_classify_intent_unknown(self):
        self.assertEqual(
            move_predictor.classify_intent("hello"),
            "unknown",
        )

    def test_extract_paths_windows(self):
        msg = r"study repos in C:\Users\X and C:/Users/Y"
        paths = move_predictor.extract_paths(msg)
        self.assertIn(r"C:\Users\X", paths)
        self.assertTrue(any("Y" in p for p in paths))

    def test_predict_uses_baseline_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "CLAUDE.md").write_text("hello", encoding="utf-8")
            (Path(tmp) / "README.md").write_text("x", encoding="utf-8")
            bundle = move_predictor.predict(tmp, "fix the bug")
            paths = [m.payload.get("file_path") for m in bundle.moves if m.kind == "read"]
            self.assertTrue(any(p.endswith("CLAUDE.md") for p in paths))
            self.assertTrue(any(p.endswith("README.md") for p in paths))

    def test_predict_local_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "magic.md").write_text("x", encoding="utf-8")
            override = {"version": 1, "always_read": ["magic.md"]}
            (tmp_path / ".first_moves.json").write_text(json.dumps(override))
            # Force a fresh load by clearing the predictor's per-process cache.
            move_predictor._LOCAL_CACHE.clear()
            bundle = move_predictor.predict(tmp, "anything")
            top = bundle.moves[0]
            self.assertTrue(top.payload.get("file_path", "").endswith("magic.md"))
            self.assertGreaterEqual(top.confidence, 0.95)

    def test_predict_intent_specific_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "fix-notes.md").write_text("x", encoding="utf-8")
            (tmp_path / "review-notes.md").write_text("x", encoding="utf-8")
            override = {
                "version": 1,
                "intent_overrides": {
                    "fix": {"always_read": ["fix-notes.md"]},
                    "review": {"always_read": ["review-notes.md"]},
                },
            }
            (tmp_path / ".first_moves.json").write_text(json.dumps(override))
            move_predictor._LOCAL_CACHE.clear()
            fix_bundle = move_predictor.predict(tmp, "fix the bug in foo")
            review_bundle = move_predictor.predict(tmp, "review my changes")
            fix_paths = [m.payload.get("file_path") for m in fix_bundle.moves
                         if m.payload.get("file_path")]
            review_paths = [m.payload.get("file_path") for m in review_bundle.moves
                            if m.payload.get("file_path")]
            self.assertTrue(any(p.endswith("fix-notes.md") for p in fix_paths))
            self.assertFalse(any(p.endswith("fix-notes.md") for p in review_paths))
            self.assertTrue(any(p.endswith("review-notes.md") for p in review_paths))

    def test_no_index_no_crash(self):
        # Should still return baseline + path-mention picks even with a missing
        # global index file.
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "CLAUDE.md").write_text("x", encoding="utf-8")
            bundle = move_predictor.predict(
                tmp,
                "explore the project",
                index_path=Path(tmp) / "nonexistent.json",
            )
            self.assertGreater(len(bundle.moves), 0)


# ---------------------------------------------------------------------------
# first_moves_db — pure-function tests
# ---------------------------------------------------------------------------

class FirstMovesDbTests(unittest.TestCase):
    def test_record_and_recall(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok = first_moves_db.record_prefetch(
                project_root=tmp,
                session_id="s1",
                prompt_sha256="abc",
                intent="explore",
                paths=["a.txt", "b.txt"],
                confidence=0.9,
            )
            self.assertTrue(ok)
            ok2 = first_moves_db.record_prefetch(
                project_root=tmp,
                session_id="s2",
                prompt_sha256="def",
                intent="fix",
                paths=["a.txt", "c.txt"],
                confidence=0.7,
            )
            self.assertTrue(ok2)
            freq = first_moves_db.recent_path_frequencies(tmp)
            # a.txt observed twice, b.txt and c.txt once each → a is heaviest.
            self.assertEqual(max(freq, key=freq.get), "a.txt")
            self.assertEqual(freq["a.txt"], 1.0)
            stats = first_moves_db.stats(tmp)
            self.assertEqual(stats.get("total_fires"), 2)
            self.assertEqual(stats.get("unique_paths"), 3)

    def test_no_db_when_no_root(self):
        self.assertEqual(first_moves_db.recent_path_frequencies(""), {})
        self.assertFalse(first_moves_db.record_prefetch(
            project_root="", session_id="x", prompt_sha256="x",
            intent="x", paths=["a"], confidence=0.5,
        ))

    def test_predictor_uses_local_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "important.txt"
            target.write_text("x", encoding="utf-8")
            # Seed the local DB so that important.txt has high observed weight.
            for i in range(5):
                first_moves_db.record_prefetch(
                    project_root=tmp, session_id=f"s{i}",
                    prompt_sha256=f"h{i}", intent="explore",
                    paths=[str(target)], confidence=0.8,
                )
            move_predictor._LOCAL_CACHE.clear()
            bundle = move_predictor.predict(tmp, "explore the codebase")
            paths = [m.payload.get("file_path") for m in bundle.moves]
            self.assertTrue(any(str(target) == p or p.endswith("important.txt") for p in paths))


# ---------------------------------------------------------------------------
# Subprocess hook integration
# ---------------------------------------------------------------------------

class HookSubprocessTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="fm_hook_test_")
        # Sandbox both the cache and the per-user fired-marker dir.
        self.env = os.environ.copy()
        self.env["WIZARD_TOOL_CACHE_DIR"] = self.tmpdir
        self.env["HOME"] = self.tmpdir
        self.env["USERPROFILE"] = self.tmpdir
        # Make a synthetic project the hook will run against.
        self.project = Path(self.tmpdir) / "proj"
        self.project.mkdir()
        (self.project / "CLAUDE.md").write_text("project instructions", encoding="utf-8")
        (self.project / "README.md").write_text("readme content", encoding="utf-8")

    def _run_first_moves(self, prompt: str, session_id: str = "s-test"):
        event = {
            "session_id": session_id,
            "cwd": str(self.project),
            "prompt": prompt,
        }
        proc = subprocess.run(
            [sys.executable, str(_HOOKS / "first_moves_hook.py")],
            input=json.dumps(event), capture_output=True, text=True,
            env=self.env, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def test_first_moves_emits_context_and_caches(self):
        proc = self._run_first_moves("explore this project")
        self.assertTrue(proc.stdout.strip(), "expected non-empty stdout")
        payload = json.loads(proc.stdout)
        ctx = payload["hookSpecificOutput"]["additionalContext"]
        self.assertIn("first_moves_hook fired", ctx)
        self.assertIn("CLAUDE.md", ctx)
        # cache db must have at least one Read row
        db = sqlite3.connect(os.path.join(self.tmpdir, "tool_cache.sqlite"))
        n = db.execute("SELECT COUNT(*) FROM tool_cache WHERE tool_name='Read'").fetchone()[0]
        self.assertGreater(n, 0)
        # per-repo .first_moves.db should exist
        self.assertTrue((self.project / ".first_moves.db").exists())

    def test_first_moves_idempotent_per_session(self):
        # The once-per-session marker prevents the canonical fire (with file
        # pre-caching) from re-running. Explicit explore prompts CAN still
        # trigger the lighter-weight secondary path; idempotency only covers
        # the prefetch side. Using a non-explore second prompt verifies the
        # marker is honoured.
        p1 = self._run_first_moves("explore", session_id="same-id")
        self.assertTrue(p1.stdout.strip())
        p2 = self._run_first_moves("just answer this question",
                                   session_id="same-id")
        # No exploratory intent, no path mention ⇒ secondary stays silent.
        self.assertEqual(p2.stdout.strip(), "")

    def test_first_moves_disabled_via_env(self):
        env = self.env.copy()
        env["WIZARD_FIRST_MOVES"] = "0"
        proc = subprocess.run(
            [sys.executable, str(_HOOKS / "first_moves_hook.py")],
            input=json.dumps({
                "session_id": "disabled",
                "cwd": str(self.project),
                "prompt": "explore",
            }),
            capture_output=True, text=True, env=env, timeout=30,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")

    def test_first_moves_skips_slash_commands(self):
        proc = self._run_first_moves("/help")
        self.assertEqual(proc.stdout.strip(), "")

    def test_secondary_predict_fires_for_mentioned_repo(self):
        # First fire seeds the canonical prefetch; second (post-marker) prompt
        # mentioning a different on-disk repo should surface a secondary
        # prediction without re-doing the once-per-session prefetch.
        seed = self._run_first_moves("explore the project", session_id="sec-test")
        self.assertTrue(seed.stdout.strip())
        # Build a sibling repo to mention in the second prompt.
        other = Path(self.tmpdir) / "other_repo"
        other.mkdir()
        (other / "README.md").write_text("other readme", encoding="utf-8")
        (other / "CLAUDE.md").write_text("other claude", encoding="utf-8")
        prompt = f"please study repo at {other} for ideas to borrow"
        proc = self._run_first_moves(prompt, session_id="sec-test")
        self.assertTrue(proc.stdout.strip(),
                        "secondary predict should emit even after first fire")
        payload = json.loads(proc.stdout)
        ctx = payload["hookSpecificOutput"]["additionalContext"]
        self.assertIn("secondary prediction", ctx)
        self.assertIn(str(other), ctx)

    def test_secondary_predict_silent_on_session_cwd(self):
        # Second turn that ONLY mentions the session cwd as an absolute path
        # AND has no exploratory verb should not surface anything new.
        seed = self._run_first_moves("explore the project", session_id="sec-skip")
        self.assertTrue(seed.stdout.strip())
        prompt = f"refresh memory of {self.project}"
        proc = self._run_first_moves(prompt, session_id="sec-skip")
        # Heuristic: absolute path mention with non-explore intent ⇒ silent.
        # (refresh maps to no intent in classify_intent; secondary should skip.)
        self.assertEqual(proc.stdout.strip(), "")

    def test_secondary_predict_fires_on_relative_subdir(self):
        # User asks Claude to "explore docs/wizard in this repo" — the
        # relative path resolves under the session cwd, which should trigger
        # secondary prediction targeted at that subdir.
        seed = self._run_first_moves("explore the project", session_id="sec-rel")
        self.assertTrue(seed.stdout.strip())
        # Build a docs/wizard subdir to give the predictor something to find.
        sub = self.project / "docs" / "wizard"
        sub.mkdir(parents=True)
        (sub / "README.md").write_text("sub readme", encoding="utf-8")
        prompt = "explore docs/wizard for ideas to wire into the main system"
        proc = self._run_first_moves(prompt, session_id="sec-rel")
        self.assertTrue(proc.stdout.strip(),
                        "secondary predict should fire for relative subdir")
        payload = json.loads(proc.stdout)
        ctx = payload["hookSpecificOutput"]["additionalContext"]
        self.assertIn("docs", ctx)

    def test_secondary_predict_fires_on_explore_without_path(self):
        # "explore both repos" — no path mentioned, but explicit explore
        # intent on a follow-up turn. Should fall back to session cwd.
        seed = self._run_first_moves("get oriented", session_id="sec-bare")
        self.assertTrue(seed.stdout.strip())
        proc = self._run_first_moves("now explore the repo more deeply",
                                     session_id="sec-bare")
        # cwd-fallback ⇒ predictor runs ⇒ reads exist ⇒ context emitted.
        self.assertTrue(proc.stdout.strip())


class ExploreInterceptTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="ei_test_")
        self.env = os.environ.copy()
        self.env["WIZARD_TOOL_CACHE_DIR"] = self.tmpdir
        self.env["HOME"] = self.tmpdir
        self.env["USERPROFILE"] = self.tmpdir
        self.project = Path(self.tmpdir) / "proj"
        self.project.mkdir()
        (self.project / "CLAUDE.md").write_text("p", encoding="utf-8")
        # Seed cache via first_moves hook.
        seed = subprocess.run(
            [sys.executable, str(_HOOKS / "first_moves_hook.py")],
            input=json.dumps({
                "session_id": "ei-seed",
                "cwd": str(self.project),
                "prompt": "explore this project",
            }),
            capture_output=True, text=True, env=self.env, timeout=30,
        )
        self.assertEqual(seed.returncode, 0, seed.stderr)

    def _intercept(self, mode: str, agent_input: dict) -> subprocess.CompletedProcess:
        env = self.env.copy()
        env["WIZARD_EXPLORE_INTERCEPT_MODE"] = mode
        return subprocess.run(
            [sys.executable, str(_HOOKS / "explore_intercept_hook.py")],
            input=json.dumps({
                "tool_name": "Agent",
                "tool_input": agent_input,
                "cwd": str(self.project),
            }),
            capture_output=True, text=True, env=env, timeout=30,
        )

    def test_off_mode_passthrough(self):
        proc = self._intercept("off", {
            "subagent_type": "Explore",
            "description": "look around",
            "prompt": "study the project",
        })
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")

    def test_hint_mode_attaches_context(self):
        proc = self._intercept("hint", {
            "subagent_type": "Explore",
            "description": "look around",
            "prompt": "study the project",
        })
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.strip())
        payload = json.loads(proc.stdout)
        self.assertIn("additionalContext", payload["hookSpecificOutput"])
        self.assertNotIn("permissionDecision", payload["hookSpecificOutput"])

    def test_deny_mode_blocks(self):
        proc = self._intercept("deny", {
            "subagent_type": "Explore",
            "description": "look around",
            "prompt": "study the project",
        })
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.strip())
        payload = json.loads(proc.stdout)
        self.assertEqual(
            payload["hookSpecificOutput"]["permissionDecision"], "deny",
        )

    def test_non_explore_subagent_ignored(self):
        proc = self._intercept("hint", {
            "subagent_type": "Plan",
            "description": "design",
            "prompt": "plan it",
        })
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")

    def test_default_mode_denies_explore_without_cache(self):
        # No env var set ⇒ falls through to default. Default is now `deny`
        # (2026-04-28 policy: block Explore in favor of first_moves_predict).
        env = self.env.copy()
        env.pop("WIZARD_EXPLORE_INTERCEPT_MODE", None)
        # Use a brand-new project_dir with no warm-cache entries.
        empty_project = Path(self.tmpdir) / "fresh"
        empty_project.mkdir()
        proc = subprocess.run(
            [sys.executable, str(_HOOKS / "explore_intercept_hook.py")],
            input=json.dumps({
                "tool_name": "Agent",
                "tool_input": {
                    "subagent_type": "Explore",
                    "description": "open-ended scan",
                    "prompt": "look around",
                },
                "cwd": str(empty_project),
            }),
            capture_output=True, text=True, env=env, timeout=15,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(proc.stdout.strip(),
                        "default mode should DENY even with cold cache")
        payload = json.loads(proc.stdout)
        self.assertEqual(
            payload["hookSpecificOutput"]["permissionDecision"], "deny"
        )
        self.assertIn(
            "first_moves_predict",
            payload["hookSpecificOutput"]["permissionDecisionReason"],
        )


# ---------------------------------------------------------------------------
# Corpus miner — synthetic transcript fixture
# ---------------------------------------------------------------------------

class EmbeddingNNTests(unittest.TestCase):
    """Embedding-NN does NOT load the heavy ML model in test — it stuffs a
    fake matrix + meta into the predictor's module-level cache and queries
    that. This keeps the test fast and dependency-free."""

    def setUp(self):
        # Force the predictor to start with a clean cache for each test.
        move_predictor._EMBED_MATRIX = None
        move_predictor._EMBED_META = None
        move_predictor._EMBED_LOAD_FAILED = False
        try:
            import numpy as np
            self.np = np
        except ImportError:
            self.skipTest("numpy not available")

    def _seed_index(self, entries: list[dict]):
        """Build a tiny synthetic embedding index in memory and shove it
        directly into the predictor's cache so we skip disk I/O + model
        loading entirely."""
        np = self.np
        # Each entry has a hand-picked direction in 3-D; tests check we
        # retrieve the right neighbor for a hand-picked query.
        vecs = np.array([e["_vec"] for e in entries], dtype=np.float32)
        # L2-normalize so cosine similarity = dot product.
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        vecs = vecs / norms
        move_predictor._EMBED_MATRIX = vecs
        move_predictor._EMBED_META = {
            "rows": len(entries),
            "embedding_dim": vecs.shape[1],
            "entries": [
                {k: v for k, v in e.items() if k != "_vec"}
                for e in entries
            ],
        }

    def test_nearest_returns_best_match(self):
        self._seed_index([
            {"_vec": [1.0, 0.0, 0.0],
             "session_id": "alpha", "tool_calls": [], "intent_text_head": "a"},
            {"_vec": [0.0, 1.0, 0.0],
             "session_id": "beta",  "tool_calls": [], "intent_text_head": "b"},
            {"_vec": [0.0, 0.0, 1.0],
             "session_id": "gamma", "tool_calls": [], "intent_text_head": "c"},
        ])
        nbs = move_predictor.nearest_historical_sessions(
            self.np.array([1.0, 0.0, 0.0], dtype=self.np.float32),
            k=2, min_similarity=0.5,
        )
        self.assertEqual(nbs[0]["session_id"], "alpha")
        self.assertAlmostEqual(nbs[0]["similarity"], 1.0, places=4)

    def test_nearest_filters_by_min_similarity(self):
        self._seed_index([
            {"_vec": [1.0, 0.0, 0.0], "session_id": "alpha",
             "tool_calls": [], "intent_text_head": "a"},
            {"_vec": [0.0, 1.0, 0.0], "session_id": "beta",
             "tool_calls": [], "intent_text_head": "b"},
        ])
        # Query orthogonal to both ⇒ similarity 0.0 ⇒ filtered out.
        nbs = move_predictor.nearest_historical_sessions(
            self.np.array([0.0, 0.0, 1.0], dtype=self.np.float32),
            k=2, min_similarity=0.55,
        )
        self.assertEqual(nbs, [])

    def test_predict_surfaces_neighbor_file_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "neighbor_only.txt"
            target.write_text("nb", encoding="utf-8")
            self._seed_index([
                {"_vec": [1.0, 0.0],
                 "session_id": "match",
                 "project_root": tmp,
                 "tool_calls": [
                     {"name": "Read", "input": {"file_path": str(target)}}
                 ],
                 "intent_text_head": "matching prompt"},
                {"_vec": [0.0, 1.0],
                 "session_id": "other",
                 "project_root": tmp,
                 "tool_calls": [
                     {"name": "Read", "input": {"file_path": str(Path(tmp) / "noexist.txt")}}
                 ],
                 "intent_text_head": "other prompt"},
            ])
            move_predictor._LOCAL_CACHE.clear()
            bundle = move_predictor.predict(
                tmp, "anything",
                query_embedding=self.np.array([1.0, 0.0], dtype=self.np.float32),
            )
            paths = [m.payload.get("file_path") for m in bundle.moves
                     if m.kind == "read" and m.payload.get("file_path")]
            self.assertIn(str(target), paths)
            self.assertTrue(any("nearest historical" in m.reason for m in bundle.moves))


class CorpusMinerTests(unittest.TestCase):
    def test_extract_session_filters_role_prompts(self):
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "session.jsonl"
            transcript.write_text("\n".join([
                json.dumps({
                    "type": "user",
                    "message": {"role": "user", "content": "You are Fenrus, supervising"},
                    "cwd": tmp, "sessionId": "x",
                }),
                json.dumps({
                    "type": "assistant",
                    "message": {"role": "assistant", "content": [
                        {"type": "tool_use", "name": "Read", "input": {"file_path": "x.py"}},
                    ]},
                }),
            ]) + "\n", encoding="utf-8")
            sys.path.insert(0, str(_SCRIPTS))
            import build_first_moves_corpus as mine  # type: ignore
            entry = mine._extract_session(transcript)
            self.assertIsNone(entry, "role-prompt session must be filtered")

    def test_extract_codex_session_skips_preambles(self):
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "rollout.jsonl"
            transcript.write_text("\n".join([
                json.dumps({
                    "type": "session_meta",
                    "payload": {"id": "x", "cwd": tmp, "timestamp": "2026-04-28T00:00:00Z"},
                }),
                # Developer prompt — skip
                json.dumps({
                    "type": "response_item",
                    "payload": {"type": "message", "role": "developer",
                                "content": [{"type": "input_text", "text": "<permissions>..."}]},
                }),
                # AGENTS.md preamble — skip
                json.dumps({
                    "type": "response_item",
                    "payload": {"type": "message", "role": "user",
                                "content": [{"type": "input_text", "text": "# AGENTS.md instructions for ..."}]},
                }),
                # environment_context preamble — skip
                json.dumps({
                    "type": "response_item",
                    "payload": {"type": "message", "role": "user",
                                "content": [{"type": "input_text", "text": "<environment_context><cwd>x</cwd></environment_context>"}]},
                }),
                # Real user prompt
                json.dumps({
                    "type": "response_item",
                    "payload": {"type": "message", "role": "user",
                                "content": [{"type": "input_text", "text": "fix the bug in foo"}]},
                }),
                # Tool call: shell_command Get-Content
                json.dumps({
                    "type": "response_item",
                    "payload": {"type": "function_call",
                                "name": "shell_command",
                                "arguments": json.dumps({"command": "Get-Content foo.py"})},
                }),
            ]) + "\n", encoding="utf-8")
            sys.path.insert(0, str(_SCRIPTS))
            import build_first_moves_corpus as mine  # type: ignore
            entry = mine._extract_codex_session(transcript)
            self.assertIsNotNone(entry)
            self.assertEqual(entry["first_user_text"], "fix the bug in foo")
            self.assertEqual(entry["source_agent"], "codex")
            # The shell_command Get-Content was promoted to a Read with file_path.
            self.assertEqual(entry["tool_calls"][0]["name"], "Read")
            self.assertEqual(entry["tool_calls"][0]["input"]["file_path"], "foo.py")

    def test_extract_session_keeps_human_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "session.jsonl"
            transcript.write_text("\n".join([
                json.dumps({
                    "type": "user",
                    "message": {"role": "user", "content": "fix the build"},
                    "cwd": tmp, "sessionId": "y", "gitBranch": "main",
                    "timestamp": "2026-04-28T00:00:00Z",
                }),
                json.dumps({
                    "type": "assistant",
                    "message": {"role": "assistant", "content": [
                        {"type": "tool_use", "name": "Read", "input": {"file_path": "main.py"}},
                        {"type": "tool_use", "name": "Bash", "input": {"command": "git status"}},
                    ]},
                }),
            ]) + "\n", encoding="utf-8")
            sys.path.insert(0, str(_SCRIPTS))
            import build_first_moves_corpus as mine  # type: ignore
            entry = mine._extract_session(transcript)
            self.assertIsNotNone(entry)
            self.assertEqual(entry["first_user_text"], "fix the build")
            self.assertEqual(len(entry["tool_calls"]), 2)


class HitTrackerTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="hit_tracker_")
        self.project = Path(self.tmpdir)
        # Seed the per-repo DB with one prefetched path.
        first_moves_db.record_prefetch(
            project_root=str(self.project),
            session_id="hit-test",
            prompt_sha256="x",
            intent="explore",
            paths=[str(self.project / "a.txt")],
            confidence=0.9,
        )

    def test_was_prefetched_recently_true(self):
        self.assertTrue(first_moves_db.was_prefetched_recently(
            str(self.project), str(self.project / "a.txt")
        ))

    def test_was_prefetched_recently_false_for_unknown(self):
        self.assertFalse(first_moves_db.was_prefetched_recently(
            str(self.project), str(self.project / "never.txt")
        ))

    def test_record_hit_increments_hit_count(self):
        ok = first_moves_db.record_hit(
            str(self.project), str(self.project / "a.txt")
        )
        self.assertTrue(ok)
        stats = first_moves_db.stats(str(self.project))
        self.assertEqual(stats.get("total_hits"), 1)
        self.assertEqual(stats.get("paths_with_hits"), 1)
        # Second hit doubles the count.
        first_moves_db.record_hit(
            str(self.project), str(self.project / "a.txt")
        )
        self.assertEqual(
            first_moves_db.stats(str(self.project))["total_hits"], 2,
        )

    def test_recent_path_frequencies_decays_stale_paths(self):
        """Stale path (last_seen far in the past) should score below a fresh
        path with the same observed count, even when the stale one has more
        observations. Cognos forgetting_penalty pattern."""
        import sqlite3
        # Two paths, one with observed=10 last_seen=30 days ago, one with
        # observed=2 last_seen=now.
        first_moves_db.record_prefetch(
            project_root=str(self.project),
            session_id="s1", prompt_sha256="x", intent="explore",
            paths=[str(self.project / "stale.txt")], confidence=0.9,
        )
        # Manually set stale.txt observed high + last_seen 60 days ago. With
        # 14-day halflife, 60 days ≈ 4.3 halflives ⇒ ~5% recency factor, so
        # 10 obs * 0.05 = 0.5 falls below fresh.txt's 2.0.
        db = self.project / first_moves_db.DB_FILENAME
        with sqlite3.connect(str(db)) as conn:
            conn.execute(
                "UPDATE path_freq SET observed = 10, last_seen = ? "
                "WHERE path = ?",
                (int(time.time()) - 60 * 86400, str(self.project / "stale.txt")),
            )
        first_moves_db.record_prefetch(
            project_root=str(self.project),
            session_id="s2", prompt_sha256="y", intent="explore",
            paths=[str(self.project / "fresh.txt")] * 2,
            confidence=0.9,
        )
        # days=120 keeps the 60-day-old stale entry inside the time filter so
        # we verify the score dropped (decay), not that it was filtered out.
        freq = first_moves_db.recent_path_frequencies(
            str(self.project), days=120,
        )
        # Fresh.txt has fewer observations but no decay, so should outscore
        # stale.txt despite the latter's 10× count. Lookup via normalized
        # form because record_prefetch + recent_path_frequencies key on the
        # casefolded forward-slash form (Cognos-style path canonicalization).
        fresh_key = first_moves_db._norm(str(self.project / "fresh.txt"))
        stale_key = first_moves_db._norm(str(self.project / "stale.txt"))
        self.assertGreater(freq[fresh_key], freq[stale_key])

    def test_recent_path_frequencies_weights_hits_higher(self):
        # Seed two paths with same observed count, only one with hits.
        first_moves_db.record_prefetch(
            project_root=str(self.project),
            session_id="s2", prompt_sha256="y", intent="explore",
            paths=[str(self.project / "b.txt")], confidence=0.9,
        )
        # a.txt picks up two hits, b.txt none.
        first_moves_db.record_hit(str(self.project), str(self.project / "a.txt"))
        first_moves_db.record_hit(str(self.project), str(self.project / "a.txt"))
        freq = first_moves_db.recent_path_frequencies(str(self.project))
        a_key = first_moves_db._norm(str(self.project / "a.txt"))
        b_key = first_moves_db._norm(str(self.project / "b.txt"))
        self.assertGreater(freq[a_key], freq[b_key])

    def test_hit_tracker_hook_credits_when_prefetched(self):
        env = os.environ.copy()
        # Same trick the existing tests use: keep HOME real, just sandbox cache.
        env["WIZARD_TOOL_CACHE_DIR"] = self.tmpdir
        proc = subprocess.run(
            [sys.executable, str(_HOOKS / "first_moves_hit_tracker_hook.py")],
            input=json.dumps({
                "tool_name": "Read",
                "tool_input": {"file_path": str(self.project / "a.txt")},
                "tool_response": {"content": "anything"},
                "cwd": str(self.project),
            }),
            capture_output=True, text=True, env=env, timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        # Hit got credited.
        self.assertEqual(
            first_moves_db.stats(str(self.project))["total_hits"], 1,
        )

    def test_hit_tracker_hook_silent_when_disabled(self):
        env = os.environ.copy()
        env["WIZARD_FIRST_MOVES"] = "0"
        proc = subprocess.run(
            [sys.executable, str(_HOOKS / "first_moves_hit_tracker_hook.py")],
            input=json.dumps({
                "tool_name": "Read",
                "tool_input": {"file_path": str(self.project / "a.txt")},
                "tool_response": {"content": "x"},
                "cwd": str(self.project),
            }),
            capture_output=True, text=True, env=env, timeout=10,
        )
        self.assertEqual(proc.returncode, 0)
        # Hit count must NOT increment when env var disables the hook.
        self.assertEqual(
            first_moves_db.stats(str(self.project)).get("total_hits", 0), 0,
        )

    def test_hit_tracker_hook_skips_unprefetched_path(self):
        env = os.environ.copy()
        proc = subprocess.run(
            [sys.executable, str(_HOOKS / "first_moves_hit_tracker_hook.py")],
            input=json.dumps({
                "tool_name": "Read",
                "tool_input": {"file_path": str(self.project / "never.txt")},
                "tool_response": {"content": "x"},
                "cwd": str(self.project),
            }),
            capture_output=True, text=True, env=env, timeout=10,
        )
        self.assertEqual(proc.returncode, 0)
        # never.txt was not prefetched ⇒ no hit row created or incremented.
        stats = first_moves_db.stats(str(self.project))
        self.assertEqual(stats.get("total_hits", 0), 0)


class McpToolsTests(unittest.TestCase):
    """Smoke-verify the MCP tool wrappers (`first_moves_predict` and
    `first_moves_stats`) so Codex / external MCP clients that call them
    don't surprise us."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(_SRC))
        # Importing the full MCP server initializes a lot of state — we only
        # need the tool handlers, so import once and lookup by name.
        import wizard_mcp_server  # type: ignore
        cls.wms = wizard_mcp_server
        cls.tools = {t["name"]: t for t in wizard_mcp_server.TOOLS}

    def test_first_moves_predict_returns_bundle(self):
        self.assertIn("first_moves_predict", self.tools)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "CLAUDE.md").write_text("p", encoding="utf-8")
            res = self.wms.tool_first_moves_predict({
                "project_root": tmp,
                "prompt": "fix the build",
                "use_embedding": False,   # keep test fast
            })
        self.assertEqual(res["intent"], "fix")
        self.assertGreater(len(res["moves"]), 0)

    def test_first_moves_stats_handles_missing_db(self):
        self.assertIn("first_moves_stats", self.tools)
        with tempfile.TemporaryDirectory() as tmp:
            res = self.wms.tool_first_moves_stats({"project_root": tmp})
        # Project has no DB yet — stats() returns {} merged with project_root.
        self.assertEqual(res["project_root"], tmp)
        self.assertNotIn("total_fires", res)

    def test_pr_draft_summary_returns_full_shape(self):
        self.assertIn("pr_draft_summary", self.tools)
        # Run against the wizard_erasmus repo itself (we know it's a git repo)
        # with target=HEAD~3 so we always have at least a few commits to summarize.
        res = self.wms.tool_pr_draft_summary({
            "project_path": str(_REPO),
            "target": "HEAD~3",
        })
        self.assertIn("title", res)
        self.assertIn("branch_suggestion", res)
        self.assertIn("body_md", res)
        self.assertIn("test_plan", res)
        self.assertIsInstance(res["commits"], list)
        # body_md always has the four canonical sections.
        for section in ("## Summary", "## Changes", "## Test plan"):
            self.assertIn(section, res["body_md"])


class EmbedClientTests(unittest.TestCase):
    """Verify the client gracefully degrades when the daemon isn't running.
    We do NOT spawn the real daemon (would force a 5-30s model load); we
    test the failure path which is what hooks actually rely on."""

    def setUp(self):
        sys.path.insert(0, str(_SRC))
        import embed_client  # type: ignore
        self.embed_client = embed_client

    def test_is_alive_returns_none_when_no_discovery(self):
        # Redirect discovery file to a path that doesn't exist.
        with tempfile.TemporaryDirectory() as tmp:
            orig = self.embed_client.DISCOVERY_PATH
            try:
                self.embed_client.DISCOVERY_PATH = Path(tmp) / "nope.json"
                self.assertIsNone(self.embed_client.is_alive(timeout=0.1))
            finally:
                self.embed_client.DISCOVERY_PATH = orig

    def test_embed_query_returns_none_when_unreachable(self):
        with tempfile.TemporaryDirectory() as tmp:
            orig = self.embed_client.DISCOVERY_PATH
            try:
                # Write a discovery file pointing at an unbound port — the
                # connect should fail fast and return None without raising.
                discovery = Path(tmp) / "wizard_embed_service.json"
                discovery.write_text(json.dumps({
                    "host": "127.0.0.1",
                    "port": 1,        # privileged port no one's listening on
                    "pid": 999999,
                    "started_at": 0,
                }))
                self.embed_client.DISCOVERY_PATH = discovery
                self.assertIsNone(
                    self.embed_client.embed_query(
                        "anything", timeout=0.1, auto_spawn=False,
                    )
                )
            finally:
                self.embed_client.DISCOVERY_PATH = orig

    def test_embed_query_empty_text_returns_none(self):
        self.assertIsNone(self.embed_client.embed_query("", auto_spawn=False))
        self.assertIsNone(self.embed_client.embed_query("   ", auto_spawn=False))


class EmbedServiceRoundTripTest(unittest.TestCase):
    """Spin up a tiny in-process server using a stub model so we don't need
    sentence-transformers at test time. Confirms the request/response framing
    is correct and the client can decode the embedding bytes."""

    def setUp(self):
        sys.path.insert(0, str(_SRC))
        import embed_service, embed_client  # type: ignore
        import numpy as np
        self.embed_service = embed_service
        self.embed_client = embed_client
        self.np = np

        # Stub model: returns a deterministic 4-dim vector based on text length.
        class _StubModel:
            def encode(_self, text, normalize_embeddings=False):
                v = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
                v = v + np.float32(len(text or "") % 7) * np.array(
                    [0.0, 1.0, 0.0, 0.0], dtype=np.float32
                )
                if normalize_embeddings:
                    n = np.linalg.norm(v)
                    if n > 0:
                        v = v / n
                return v

        embed_service._model = _StubModel()
        # Bind on a random port; serve in a daemon thread.
        self.server = embed_service._ThreadedServer(
            ("127.0.0.1", 0), embed_service._Handler
        )
        self.port = self.server.server_address[1]
        self._th = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        self._th.start()

        # Sandbox the discovery file so we can't pollute the user's home.
        self.tmpdir = tempfile.mkdtemp(prefix="embed_rt_")
        discovery = Path(self.tmpdir) / "wizard_embed_service.json"
        discovery.write_text(json.dumps({
            "host": "127.0.0.1", "port": self.port, "pid": os.getpid(),
            "started_at": int(time.time()),
        }))
        self._orig_discovery = embed_client.DISCOVERY_PATH
        embed_client.DISCOVERY_PATH = discovery

    def tearDown(self):
        try:
            self.embed_client.DISCOVERY_PATH = self._orig_discovery
        except Exception:
            pass
        try:
            self.server.shutdown()
            self.server.server_close()
        except Exception:
            pass

    def test_ping_returns_pong(self):
        info = self.embed_client.is_alive(timeout=1.0)
        self.assertIsNotNone(info)
        self.assertTrue(info.get("pong"))

    def test_embed_returns_float32_bytes(self):
        vec = self.embed_client.embed_query(
            "hello world", timeout=2.0, auto_spawn=False,
        )
        self.assertIsNotNone(vec)
        self.assertEqual(len(vec), 4 * 4)
        arr = self.np.frombuffer(vec, dtype=self.np.float32)
        # Stub returns a normalized 4-dim vec — magnitude ~= 1.
        self.assertAlmostEqual(float(self.np.linalg.norm(arr)), 1.0, places=4)


# Need threading import for the embed roundtrip test; import once at module
# scope rather than re-importing inside setUp.
import threading  # noqa: E402


if __name__ == "__main__":
    unittest.main()
