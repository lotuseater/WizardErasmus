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
from unittest import mock
from contextlib import redirect_stdout
from collections import Counter
from io import StringIO
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_SRC = _REPO / "src" / "mcp"
_HOOKS = _SRC / "hooks"
_SCRIPTS = _REPO / "scripts"

# Make src/mcp importable for the in-process tests.
sys.path.insert(0, str(_SRC))

import move_predictor  # type: ignore  # noqa: E402
import first_moves_db  # type: ignore  # noqa: E402
import session_start_hook  # type: ignore  # noqa: E402


def _real_supervision_prompt(project_path: Path) -> str:
    return f"""You are Erasmus supervising a live Wizard Team App run.
Current phase: validation.
This is a supervision-only turn. Do not do the work yourself. Do not edit files,
do not run builds/tests, and do not write code in this turn. Use only the
transcripts and the smallest necessary read-only checks.

Project path: {project_path}
Work inside this directory. Use relative file paths from there.

Peer leader state:
=== Fenrus ===
status: unknown
status_reason: reviewing the final synthesis before completion
recent_transcript:
<no transcript yet>
"""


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
        self.assertEqual(
            move_predictor.classify_intent("debug the regression in foo"),
            "fix",
        )

    def test_classify_intent_improve_as_implementation(self):
        self.assertEqual(
            move_predictor.classify_intent("improve first_moves quality"),
            "implement",
        )
        self.assertEqual(
            move_predictor.classify_intent("harden the cache refresh path"),
            "implement",
        )

    def test_json_loaders_cache_by_path_not_only_mtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixed_ns = 1_700_000_000_000_000_000

            def write_json(path: Path, payload: dict) -> None:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
                os.utime(path, ns=(fixed_ns, fixed_ns))

            index_a = root / "a" / "index.json"
            index_b = root / "b" / "index.json"
            cooccur_a = root / "a" / "cooccur.json"
            cooccur_b = root / "b" / "cooccur.json"
            overlay_a = root / "a" / "overlay.json"
            overlay_b = root / "b" / "overlay.json"
            shard_a = root / "a" / "first_moves"
            shard_b = root / "b" / "first_moves"
            write_json(index_a, {"marker": "a"})
            write_json(index_b, {"marker": "b"})
            write_json(cooccur_a, {"marker": "a"})
            write_json(cooccur_b, {"marker": "b"})
            write_json(overlay_a, {"marker": "a"})
            write_json(overlay_b, {"marker": "b"})
            write_json(shard_a / "manifest.json", {"marker": "a"})
            write_json(shard_b / "manifest.json", {"marker": "b"})

            old_state = {
                name: getattr(move_predictor, name)
                for name in (
                    "_INDEX_CACHE", "_INDEX_MTIME", "_INDEX_CACHE_KEY",
                    "_COOCCUR_CACHE", "_COOCCUR_MTIME", "_COOCCUR_CACHE_KEY",
                    "_SHARD_MANIFEST_CACHE", "_SHARD_MANIFEST_MTIME", "_SHARD_MANIFEST_CACHE_KEY",
                    "_LOGIC_OVERLAY_CACHE", "_LOGIC_OVERLAY_MTIME", "_LOGIC_OVERLAY_CACHE_KEY",
                )
            }
            try:
                for cache_name in (
                    "_INDEX_CACHE", "_COOCCUR_CACHE",
                    "_SHARD_MANIFEST_CACHE", "_LOGIC_OVERLAY_CACHE",
                ):
                    setattr(move_predictor, cache_name, None)
                for meta_name in (
                    "_INDEX_MTIME", "_INDEX_CACHE_KEY",
                    "_COOCCUR_MTIME", "_COOCCUR_CACHE_KEY",
                    "_SHARD_MANIFEST_MTIME", "_SHARD_MANIFEST_CACHE_KEY",
                    "_LOGIC_OVERLAY_MTIME", "_LOGIC_OVERLAY_CACHE_KEY",
                ):
                    setattr(move_predictor, meta_name, None)

                self.assertEqual(move_predictor.load_index(index_a)["marker"], "a")
                self.assertEqual(move_predictor.load_index(index_b)["marker"], "b")
                self.assertEqual(move_predictor.load_cooccurrence(cooccur_a)["marker"], "a")
                self.assertEqual(move_predictor.load_cooccurrence(cooccur_b)["marker"], "b")
                self.assertEqual(move_predictor.load_logic_overlay(overlay_a)["marker"], "a")
                self.assertEqual(move_predictor.load_logic_overlay(overlay_b)["marker"], "b")
                self.assertEqual(move_predictor.load_shard_manifest(shard_a)["marker"], "a")
                self.assertEqual(move_predictor.load_shard_manifest(shard_b)["marker"], "b")
            finally:
                for name, value in old_state.items():
                    setattr(move_predictor, name, value)

    def test_json_loader_invalidates_same_path_when_size_changes_at_same_mtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "index.json"
            project = root / "project"
            project.mkdir()
            local_override = project / ".first_moves.json"
            shard_root = root / "first_moves"
            project_shard = shard_root / "projects" / "project.json"
            topic_shard = shard_root / "topics" / "logic.json"
            fixed_ns = 1_700_000_001_000_000_000
            old_state = {}
            for name in (
                "_INDEX_CACHE", "_INDEX_MTIME", "_INDEX_CACHE_KEY",
                "_LOCAL_CACHE",
                "_SHARD_MANIFEST_CACHE", "_SHARD_MANIFEST_MTIME", "_SHARD_MANIFEST_CACHE_KEY",
                "_PROJECT_SHARD_CACHE", "_TOPIC_SHARD_CACHE",
            ):
                value = getattr(move_predictor, name)
                old_state[name] = dict(value) if isinstance(value, dict) else value

            def write_fixed(json_path: Path, payload: dict) -> None:
                json_path.parent.mkdir(parents=True, exist_ok=True)
                json_path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
                os.utime(json_path, ns=(fixed_ns, fixed_ns))

            try:
                move_predictor._INDEX_CACHE = None
                move_predictor._INDEX_MTIME = None
                move_predictor._INDEX_CACHE_KEY = None
                move_predictor._LOCAL_CACHE.clear()
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._SHARD_MANIFEST_MTIME = None
                move_predictor._SHARD_MANIFEST_CACHE_KEY = None
                move_predictor._PROJECT_SHARD_CACHE.clear()
                move_predictor._TOPIC_SHARD_CACHE.clear()

                write_fixed(path, {"marker": "a"})
                self.assertEqual(move_predictor.load_index(path)["marker"], "a")
                write_fixed(path, {"marker": "changed"})
                self.assertEqual(move_predictor.load_index(path)["marker"], "changed")

                write_fixed(local_override, {"always_read": ["a.py"]})
                self.assertEqual(
                    move_predictor.load_local_overrides(str(project))["always_read"],
                    ["a.py"],
                )
                write_fixed(local_override, {"always_read": ["changed.py"]})
                self.assertEqual(
                    move_predictor.load_local_overrides(str(project))["always_read"],
                    ["changed.py"],
                )

                project_key = os.path.normcase(os.path.normpath(str(project)))
                write_fixed(shard_root / "manifest.json", {
                    "projects": {project_key: {"path": "projects/project.json"}},
                    "topics": {"logic": {"path": "topics/logic.json"}},
                })
                write_fixed(project_shard, {"marker": "a"})
                self.assertEqual(
                    move_predictor.load_project_shard(str(project), shard_root)["marker"],
                    "a",
                )
                write_fixed(project_shard, {"marker": "changed"})
                self.assertEqual(
                    move_predictor.load_project_shard(str(project), shard_root)["marker"],
                    "changed",
                )

                write_fixed(topic_shard, {"marker": "a"})
                self.assertEqual(move_predictor.load_topic_shard("logic", shard_root)["marker"], "a")
                write_fixed(topic_shard, {"marker": "changed"})
                self.assertEqual(
                    move_predictor.load_topic_shard("logic", shard_root)["marker"],
                    "changed",
                )
            finally:
                for name, value in old_state.items():
                    setattr(move_predictor, name, value)

    def test_json_loader_invalidates_same_size_rewrite_at_same_mtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "index.json"
            fixed_ns = 1_700_000_002_000_000_000
            old_state = {
                name: getattr(move_predictor, name)
                for name in ("_INDEX_CACHE", "_INDEX_MTIME", "_INDEX_CACHE_KEY")
            }

            def write_marker(marker: str) -> None:
                path.write_text(json.dumps({"marker": marker}), encoding="utf-8")
                os.utime(path, ns=(fixed_ns, fixed_ns))

            try:
                move_predictor._INDEX_CACHE = None
                move_predictor._INDEX_MTIME = None
                move_predictor._INDEX_CACHE_KEY = None

                write_marker("aa")
                self.assertEqual(move_predictor.load_index(path)["marker"], "aa")
                write_marker("bb")
                self.assertEqual(move_predictor.load_index(path)["marker"], "bb")
            finally:
                for name, value in old_state.items():
                    setattr(move_predictor, name, value)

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

    def test_whole_repo_explore_prompt_classifier(self):
        self.assertTrue(move_predictor.is_whole_repo_explore_prompt("study the repo"))
        self.assertTrue(move_predictor.is_whole_repo_explore_prompt("explore this project"))
        self.assertFalse(move_predictor.is_whole_repo_explore_prompt("study src/foo.cpp"))
        self.assertFalse(move_predictor.is_whole_repo_explore_prompt("fix the build"))

    def test_repo_readonly_prompt_classifier_handles_real_supervision_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            prompt = _real_supervision_prompt(Path(tmp))
            self.assertTrue(move_predictor.is_repo_readonly_prompt(prompt, tmp))

    def test_extract_paths_windows(self):
        msg = r"study repos in C:\Users\X and C:/Users/Y"
        paths = move_predictor.extract_paths(msg)
        self.assertIn(r"C:\Users\X", paths)
        self.assertTrue(any("Y" in p for p in paths))

    def test_extract_paths_relative_subdir_does_not_emit_unix_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "wizard").mkdir(parents=True)
            paths = move_predictor.extract_paths(
                "explore docs/wizard for ideas", project_root=tmp,
            )
            self.assertEqual(paths, [str(root / "docs" / "wizard")])

    def test_predict_uses_baseline_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "CLAUDE.md").write_text("hello", encoding="utf-8")
            (Path(tmp) / "README.md").write_text("x", encoding="utf-8")
            (Path(tmp) / "SECURITY.md").write_text("secure", encoding="utf-8")
            bundle = move_predictor.predict(tmp, "fix the bug")
            paths = [m.payload.get("file_path") for m in bundle.moves if m.kind == "read"]
            self.assertTrue(any(p.endswith("CLAUDE.md") for p in paths))
            self.assertTrue(any(p.endswith("README.md") for p in paths))
            self.assertTrue(any(p.endswith("SECURITY.md") for p in paths))

    def test_cache_current_structure_pins_require_cache_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in (
                "src/mcp/tool_cache.py",
                "src/mcp/hooks/codex_cache_bridge.py",
                "src/mcp/hooks/pretool_cache_hook.py",
                "src/team_app/screenshot_capture.py",
            ):
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                str(root),
                "fix hit testing in team app screenshot capture",
                index_path=root / "missing_first_moves_index.json",
            )
            paths = [
                m.payload.get("file_path", "")
                for m in bundle.moves
                if m.kind == "read"
            ]
            normalized_paths = [path.replace("\\", "/") for path in paths]

            self.assertFalse(any(path.endswith("src/mcp/tool_cache.py") for path in normalized_paths), paths)
            self.assertFalse(any(path.endswith("codex_cache_bridge.py") for path in normalized_paths), paths)
            self.assertFalse(any(path.endswith("pretool_cache_hook.py") for path in normalized_paths), paths)

    def test_cache_current_structure_pins_still_route_cache_prompts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in (
                "src/mcp/tool_cache.py",
                "src/mcp/hooks/codex_cache_bridge.py",
                "src/mcp/hooks/pretool_cache_hook.py",
            ):
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                str(root),
                "fix cache hit stats in the Codex cache bridge",
                index_path=root / "missing_first_moves_index.json",
            )
            paths = [
                m.payload.get("file_path", "")
                for m in bundle.moves
                if m.kind == "read"
            ]
            normalized_paths = [path.replace("\\", "/") for path in paths]

            self.assertTrue(any(path.endswith("src/mcp/tool_cache.py") for path in normalized_paths), paths)
            self.assertTrue(any(path.endswith("codex_cache_bridge.py") for path in normalized_paths), paths)

    def test_generic_token_prompts_do_not_pin_cache_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in (
                "src/mcp/tool_cache.py",
                "src/mcp/hooks/codex_cache_bridge.py",
                "src/auth/token_refresh.py",
                "src/auth/auth_token_store.py",
            ):
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                str(root),
                "fix auth token refresh failures",
                index_path=root / "missing_first_moves_index.json",
            )
            paths = [
                m.payload.get("file_path", "")
                for m in bundle.moves
                if m.kind == "read"
            ]
            normalized_paths = [path.replace("\\", "/") for path in paths]

            self.assertFalse(any(path.endswith("src/mcp/tool_cache.py") for path in normalized_paths), paths)
            self.assertFalse(any(path.endswith("codex_cache_bridge.py") for path in normalized_paths), paths)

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

    def test_logic_overlay_adds_existing_offline_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "CLAUDE.md").write_text("x", encoding="utf-8")
            target = root / "src" / "hidden_candidate.py"
            target.parent.mkdir()
            target.write_text("x", encoding="utf-8")
            overlay = {
                "version": 1,
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "path_priors": [{
                        "path": str(target),
                        "score": 1.0,
                        "tags": ["logic", "overlay", "target"],
                        "reason": "offline logic overlay test",
                        }],
                    },
                },
            }
            overlay_path = root / "overlay.json"
            overlay_path.write_text(json.dumps(overlay), encoding="utf-8")

            bundle = move_predictor.predict(
                str(root),
                "study the logic overlay target",
                index_path=root / "missing-index.json",
                logic_overlay_path=overlay_path,
                use_logic_overlay=True,
                use_current_structure=False,
            )

            paths = [
                m.payload.get("file_path", "")
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertIn(str(target), paths)
            self.assertIn("logic overlay: 1 candidate(s)", bundle.notes)
            target_move = next(
                m for m in bundle.moves
                if m.kind == "read" and m.payload.get("file_path") == str(target)
            )
            self.assertEqual(target_move.payload.get("source_layer"), "cached_overlay")
            self.assertEqual(target_move.payload.get("logic_mode"), "cached")

    def test_logic_advice_reads_cached_overlay_without_predicting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "logic_bridge.py"
            target.write_text("x", encoding="utf-8")
            overlay_path = root / "overlay.json"
            overlay_path.write_text(json.dumps({
                "version": 1,
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "path_priors": [{
                            "path": str(target),
                            "score": 0.9,
                            "tags": ["logic", "bridge"],
                            "reason": "cached logic advisor test",
                        }],
                    },
                },
            }), encoding="utf-8")

            advice = move_predictor.logic_advice(
                str(root),
                "study the logic bridge",
                logic_overlay_path=overlay_path,
                min_score=0.85,
            )

            self.assertEqual(advice["status"], "ok")
            self.assertEqual(advice["candidates"][0]["path"], str(target))
            self.assertEqual(advice["candidates"][0]["reason"], "cached logic advisor test")

    @unittest.skipUnless(os.name == "nt", "case-insensitive path casing check is Windows-specific")
    def test_logic_advice_canonicalizes_normcased_cached_overlay_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target_dir = root / "Src"
            target_dir.mkdir()
            target = target_dir / "LogicBridge.py"
            target.write_text("x", encoding="utf-8")
            overlay_path = root / "overlay.json"
            overlay_path.write_text(json.dumps({
                "version": 1,
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "path_priors": [{
                            "path": os.path.normcase(os.path.normpath(str(target))),
                            "score": 0.9,
                            "tags": ["logic", "bridge"],
                            "reason": "cached logic advisor test",
                        }],
                    },
                },
            }), encoding="utf-8")

            advice = move_predictor.logic_advice(
                str(root),
                "study the logic bridge",
                logic_overlay_path=overlay_path,
                min_score=0.85,
            )

            self.assertEqual(advice["status"], "ok")
            self.assertEqual(advice["candidates"][0]["path"], str(target.resolve(strict=True)))
            self.assertIn("LogicBridge.py", advice["candidates"][0]["path"])

    def test_logic_advice_rejects_cached_overlay_path_outside_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            other = Path(tmp) / "other"
            root.mkdir()
            other.mkdir()
            outside = other / "logic_bridge.py"
            outside.write_text("x", encoding="utf-8")
            overlay_path = Path(tmp) / "overlay.json"
            overlay_path.write_text(json.dumps({
                "version": 1,
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "path_priors": [{
                            "path": str(outside),
                            "score": 1.0,
                            "tags": ["logic", "bridge"],
                            "reason": "outside project cached candidate",
                        }],
                    },
                },
            }), encoding="utf-8")

            advice = move_predictor.logic_advice(
                str(root),
                "study the logic bridge",
                logic_overlay_path=overlay_path,
                min_score=0.85,
            )

        self.assertEqual(advice["status"], "no_candidates")
        self.assertEqual(advice["candidates"], [])

    def test_logic_advice_auto_skips_live_when_cached_overlay_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "logic_bridge.py"
            target.write_text("x", encoding="utf-8")
            overlay_path = root / "overlay.json"
            overlay_path.write_text(json.dumps({
                "version": 1,
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "path_priors": [{
                            "path": str(target),
                            "score": 0.95,
                            "tags": ["logic", "bridge"],
                            "reason": "cached auto gate test",
                        }],
                    },
                },
            }), encoding="utf-8")

            old_live_entries = move_predictor._live_logic_candidate_entries
            old_quality_gate = move_predictor._auto_live_quality_gate
            try:
                def fail_live(*_args, **_kwargs):
                    raise AssertionError("auto should not invoke live logic")

                def fail_quality_gate(*_args, **_kwargs):
                    raise AssertionError("cached overlay should avoid telemetry gate")

                move_predictor._live_logic_candidate_entries = fail_live
                move_predictor._auto_live_quality_gate = fail_quality_gate
                advice = move_predictor.logic_advice(
                    str(root),
                    "study logic bridge",
                    logic_overlay_path=overlay_path,
                    logic_mode="auto",
                    min_score=0.85,
                    timeout_ms=2500,
                )
            finally:
                move_predictor._live_logic_candidate_entries = old_live_entries
                move_predictor._auto_live_quality_gate = old_quality_gate

        self.assertEqual(advice["status"], "ok")
        self.assertIsNone(advice["live_status"])
        self.assertEqual(advice["sources"], ["cached_overlay"])
        self.assertEqual(advice["candidates"][0]["path"], str(target))
        self.assertEqual(advice["candidates"][0]["source_layer"], "cached_overlay")

    def test_logic_advice_auto_uses_live_when_cached_overlay_does_not_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cached = root / "unrelated.py"
            target = root / "logic_bridge.py"
            cached.write_text("x", encoding="utf-8")
            target.write_text("x", encoding="utf-8")
            overlay_path = root / "overlay.json"
            overlay_path.write_text(json.dumps({
                "version": 1,
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "path_priors": [{
                            "path": str(cached),
                            "score": 0.95,
                            "tags": ["unrelated"],
                            "reason": "cached non-match",
                        }],
                    },
                },
            }), encoding="utf-8")

            calls = Counter()
            old_live_entries = move_predictor._live_logic_candidate_entries
            old_swi = move_predictor._run_live_swi
            old_problog = move_predictor._run_live_problog
            try:
                def fake_live_entries(_project_root, _prompt):
                    calls["entries"] += 1
                    return [{
                        "path": str(target),
                        "score": 0.9,
                        "tags": ["logic", "bridge"],
                        "reason": "fake live candidate",
                    }]

                def fake_swi(entries, budget_ms):
                    calls["swi"] += 1
                    self.assertGreaterEqual(budget_ms, 150)
                    return {str(target)}, {
                        "status": "ok",
                        "candidate_count": len(entries),
                        "budget_ms": budget_ms,
                    }

                def fail_problog(*_args, **_kwargs):
                    raise AssertionError("auto budget should skip ProbLog here")

                move_predictor._live_logic_candidate_entries = fake_live_entries
                move_predictor._run_live_swi = fake_swi
                move_predictor._run_live_problog = fail_problog
                advice = move_predictor.logic_advice(
                    str(root),
                    "study logic bridge",
                    logic_overlay_path=overlay_path,
                    logic_mode="auto",
                    min_score=0.85,
                    timeout_ms=1200,
                )
            finally:
                move_predictor._live_logic_candidate_entries = old_live_entries
                move_predictor._run_live_swi = old_swi
                move_predictor._run_live_problog = old_problog

        self.assertEqual(calls["entries"], 1)
        self.assertEqual(calls["swi"], 1)
        self.assertEqual(advice["status"], "ok")
        self.assertEqual(advice["live_status"]["swi"]["status"], "ok")
        self.assertEqual(advice["candidates"][0]["path"], str(target))
        self.assertEqual(advice["candidates"][0]["source_layer"], "live_swi")

    def test_logic_advice_auto_default_timeout_can_enter_live_lane(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "logic_bridge.py"
            target.write_text("x", encoding="utf-8")

            calls = Counter()
            old_live_entries = move_predictor._live_logic_candidate_entries
            old_swi = move_predictor._run_live_swi
            old_problog = move_predictor._run_live_problog
            try:
                def fake_live_entries(_project_root, _prompt):
                    calls["entries"] += 1
                    return [{
                        "path": str(target),
                        "score": 0.9,
                        "tags": ["logic", "bridge"],
                        "reason": "fake live candidate",
                    }]

                def fake_swi(entries, budget_ms):
                    calls["swi"] += 1
                    self.assertGreaterEqual(budget_ms, 150)
                    return {str(target)}, {
                        "status": "ok",
                        "candidate_count": len(entries),
                        "budget_ms": budget_ms,
                    }

                def fake_problog(entries, budget_ms):
                    calls["problog"] += 1
                    return {}, {
                        "status": "ok",
                        "candidate_count": len(entries),
                        "budget_ms": budget_ms,
                    }

                move_predictor._live_logic_candidate_entries = fake_live_entries
                move_predictor._run_live_swi = fake_swi
                move_predictor._run_live_problog = fake_problog
                advice = move_predictor.logic_advice(
                    str(root),
                    "study prolog logic bridge",
                    logic_mode="auto",
                    min_score=0.85,
                )
            finally:
                move_predictor._live_logic_candidate_entries = old_live_entries
                move_predictor._run_live_swi = old_swi
                move_predictor._run_live_problog = old_problog

        self.assertEqual(calls["entries"], 1)
        self.assertEqual(calls["swi"], 1)
        self.assertEqual(advice["status"], "ok")
        self.assertEqual(advice["mode"], "auto")
        self.assertEqual(advice["candidates"][0]["path"], str(target))
        self.assertEqual(advice["candidates"][0]["source_layer"], "live_swi")

    def test_logic_advice_auto_default_timeout_reserves_problog_for_explicit_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "probabilistic_reasoner.py"
            target.write_text("x", encoding="utf-8")

            calls = Counter()
            budgets = {}
            old_live_entries = move_predictor._live_logic_candidate_entries
            old_swi = move_predictor._run_live_swi
            old_problog = move_predictor._run_live_problog
            try:
                def fake_live_entries(_project_root, _prompt):
                    calls["entries"] += 1
                    return [{
                        "path": str(target),
                        "score": 0.9,
                        "tags": ["logic", "problog", "probability"],
                        "reason": "fake problog candidate",
                    }]

                def fake_swi(entries, budget_ms):
                    calls["swi"] += 1
                    budgets["swi"] = budget_ms
                    self.assertGreaterEqual(budget_ms, 150)
                    self.assertLessEqual(budget_ms, 1000)
                    return set(), {
                        "status": "ok",
                        "candidate_count": len(entries),
                        "budget_ms": budget_ms,
                    }

                def fake_problog(entries, budget_ms):
                    calls["problog"] += 1
                    budgets["problog"] = budget_ms
                    self.assertGreaterEqual(budget_ms, 500)
                    return {str(target): 0.80}, {
                        "status": "ok",
                        "candidate_count": len(entries),
                        "budget_ms": budget_ms,
                    }

                move_predictor._live_logic_candidate_entries = fake_live_entries
                move_predictor._run_live_swi = fake_swi
                move_predictor._run_live_problog = fake_problog
                advice = move_predictor.logic_advice(
                    str(root),
                    "study problog probability reasoner",
                    logic_mode="auto",
                    min_score=0.85,
                )
            finally:
                move_predictor._live_logic_candidate_entries = old_live_entries
                move_predictor._run_live_swi = old_swi
                move_predictor._run_live_problog = old_problog

        self.assertEqual(calls["entries"], 1)
        self.assertEqual(calls["swi"], 1)
        self.assertEqual(calls["problog"], 1)
        self.assertEqual(advice["status"], "ok")
        self.assertEqual(advice["live_status"]["swi"]["status"], "ok")
        self.assertEqual(advice["live_status"]["problog"]["status"], "ok")
        self.assertEqual(
            advice["effective_timeout_ms"],
            move_predictor._AUTO_LIVE_PROBLOG_MIN_TIMEOUT_MS,
        )
        self.assertEqual(
            advice["live_status"]["effective_timeout_ms"],
            move_predictor._AUTO_LIVE_PROBLOG_MIN_TIMEOUT_MS,
        )
        self.assertEqual(advice["candidates"][0]["path"], str(target))
        self.assertEqual(advice["candidates"][0]["source_layer"], "live_problog")
        self.assertGreaterEqual(budgets["problog"], 500)

    def test_logic_advice_auto_caps_problog_candidate_set_for_default_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            targets = []
            for idx in range(move_predictor._AUTO_LIVE_PROBLOG_MAX_CANDIDATES + 8):
                target = root / f"probabilistic_reasoner_{idx}.py"
                target.write_text("x", encoding="utf-8")
                targets.append(target)

            calls = Counter()
            seen = {}
            old_live_entries = move_predictor._live_logic_candidate_entries
            old_swi = move_predictor._run_live_swi
            old_problog = move_predictor._run_live_problog
            try:
                def fake_live_entries(_project_root, _prompt):
                    calls["entries"] += 1
                    return [
                        {
                            "path": str(target),
                            "score": 0.9,
                            "tags": ["logic", "problog", "probability"],
                            "reason": "fake problog candidate",
                        }
                        for target in targets
                    ]

                def fake_swi(entries, budget_ms):
                    calls["swi"] += 1
                    return set(), {
                        "status": "ok",
                        "candidate_count": len(entries),
                        "budget_ms": budget_ms,
                    }

                def fake_problog(entries, budget_ms):
                    calls["problog"] += 1
                    seen["candidate_count"] = len(entries)
                    self.assertLessEqual(
                        len(entries),
                        move_predictor._AUTO_LIVE_PROBLOG_MAX_CANDIDATES,
                    )
                    return {str(targets[0]): 0.80}, {
                        "status": "ok",
                        "candidate_count": len(entries),
                        "budget_ms": budget_ms,
                    }

                move_predictor._live_logic_candidate_entries = fake_live_entries
                move_predictor._run_live_swi = fake_swi
                move_predictor._run_live_problog = fake_problog
                advice = move_predictor.logic_advice(
                    str(root),
                    "study problog probability reasoner",
                    logic_mode="auto",
                    min_score=0.85,
                )
            finally:
                move_predictor._live_logic_candidate_entries = old_live_entries
                move_predictor._run_live_swi = old_swi
                move_predictor._run_live_problog = old_problog

        self.assertEqual(calls["entries"], 1)
        self.assertEqual(calls["swi"], 1)
        self.assertEqual(calls["problog"], 1)
        self.assertEqual(
            seen["candidate_count"],
            move_predictor._AUTO_LIVE_PROBLOG_MAX_CANDIDATES,
        )
        self.assertEqual(
            advice["live_status"]["problog"]["candidate_count"],
            move_predictor._AUTO_LIVE_PROBLOG_MAX_CANDIDATES,
        )

    def test_live_logic_candidate_entries_avoid_dirty_fingerprint_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            (root / "CLAUDE.md").write_text("x", encoding="utf-8")
            (root / "README.md").write_text("x", encoding="utf-8")
            (root / "pyproject.toml").write_text("x", encoding="utf-8")
            target = src / "probabilistic_reasoner.py"
            target.write_text("x", encoding="utf-8")

            old_repo_fingerprint = move_predictor._repo_fingerprint
            try:
                def fail_fingerprint(*_args, **_kwargs):
                    raise AssertionError("live candidate scan should not fingerprint repo")

                move_predictor._repo_fingerprint = fail_fingerprint
                entries = move_predictor._live_logic_candidate_entries(
                    str(root),
                    "study problog probability reasoner",
                )
            finally:
                move_predictor._repo_fingerprint = old_repo_fingerprint

        paths = {entry.get("path") for entry in entries}
        self.assertIn(str(target.resolve()), paths)

    def test_logic_advice_auto_uses_live_when_cached_overlay_match_is_outside_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            other = Path(tmp) / "other"
            root.mkdir()
            other.mkdir()
            outside = other / "logic_bridge.py"
            target = root / "logic_bridge.py"
            outside.write_text("x", encoding="utf-8")
            target.write_text("x", encoding="utf-8")
            overlay_path = Path(tmp) / "overlay.json"
            overlay_path.write_text(json.dumps({
                "version": 1,
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "path_priors": [{
                            "path": str(outside),
                            "score": 1.0,
                            "tags": ["logic", "bridge"],
                            "reason": "outside project cached candidate",
                        }],
                    },
                },
            }), encoding="utf-8")

            calls = Counter()
            old_live_entries = move_predictor._live_logic_candidate_entries
            old_swi = move_predictor._run_live_swi
            old_problog = move_predictor._run_live_problog
            try:
                def fake_live_entries(_project_root, _prompt):
                    calls["entries"] += 1
                    return [{
                        "path": str(target),
                        "score": 0.9,
                        "tags": ["logic", "bridge"],
                        "reason": "fake live candidate",
                    }]

                def fake_swi(entries, budget_ms):
                    calls["swi"] += 1
                    return {str(target)}, {
                        "status": "ok",
                        "candidate_count": len(entries),
                        "budget_ms": budget_ms,
                    }

                def fail_problog(*_args, **_kwargs):
                    raise AssertionError("auto budget should skip ProbLog here")

                move_predictor._live_logic_candidate_entries = fake_live_entries
                move_predictor._run_live_swi = fake_swi
                move_predictor._run_live_problog = fail_problog
                advice = move_predictor.logic_advice(
                    str(root),
                    "study prolog logic bridge",
                    logic_overlay_path=overlay_path,
                    logic_mode="auto",
                    min_score=0.85,
                    timeout_ms=1200,
                )
            finally:
                move_predictor._live_logic_candidate_entries = old_live_entries
                move_predictor._run_live_swi = old_swi
                move_predictor._run_live_problog = old_problog

        self.assertEqual(calls["entries"], 1)
        self.assertEqual(calls["swi"], 1)
        self.assertEqual(advice["status"], "ok")
        self.assertEqual(advice["candidates"][0]["path"], str(target))
        self.assertEqual(advice["candidates"][0]["source_layer"], "live_swi")

    def test_logic_advice_auto_skips_live_when_existing_reads_are_sufficient(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            existing = []
            for name in ("a.py", "b.py", "c.py"):
                path = root / name
                path.write_text("x", encoding="utf-8")
                existing.append(str(path))

            old_live_entries = move_predictor._live_logic_candidate_entries
            old_quality_gate = move_predictor._auto_live_quality_gate
            try:
                def fail_live(*_args, **_kwargs):
                    raise AssertionError("auto should not invoke live logic")

                def fail_quality_gate(*_args, **_kwargs):
                    raise AssertionError("sufficient reads should avoid telemetry gate")

                move_predictor._live_logic_candidate_entries = fail_live
                move_predictor._auto_live_quality_gate = fail_quality_gate
                advice = move_predictor.logic_advice(
                    str(root),
                    "study cache hooks",
                    existing_read_paths=existing,
                    logic_mode="auto",
                    min_score=0.85,
                    timeout_ms=2500,
                )
            finally:
                move_predictor._live_logic_candidate_entries = old_live_entries
                move_predictor._auto_live_quality_gate = old_quality_gate

        self.assertEqual(advice["status"], "no_overlay")
        self.assertIsNone(advice["live_status"])
        self.assertEqual(advice["candidates"], [])

    def test_logic_advice_auto_allows_explicit_reasoner_prompt_after_existing_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            existing = []
            for name in ("CLAUDE.md", "AGENTS.md", "README.md", "pyproject.toml"):
                path = root / name
                path.write_text("x", encoding="utf-8")
                existing.append(str(path))
            target = root / "prolog_reasoner.py"
            target.write_text("x", encoding="utf-8")

            calls = Counter()
            old_live_entries = move_predictor._live_logic_candidate_entries
            old_swi = move_predictor._run_live_swi
            old_problog = move_predictor._run_live_problog
            try:
                def fake_live_entries(_project_root, _prompt):
                    calls["entries"] += 1
                    return [{
                        "path": str(target),
                        "score": 0.9,
                        "tags": ["logic", "prolog", "reasoner"],
                        "reason": "fake live candidate",
                    }]

                def fake_swi(entries, budget_ms):
                    calls["swi"] += 1
                    self.assertGreaterEqual(budget_ms, 150)
                    return {str(target)}, {
                        "status": "ok",
                        "candidate_count": len(entries),
                        "budget_ms": budget_ms,
                    }

                def fail_problog(*_args, **_kwargs):
                    raise AssertionError("bounded auto budget should skip ProbLog here")

                move_predictor._live_logic_candidate_entries = fake_live_entries
                move_predictor._run_live_swi = fake_swi
                move_predictor._run_live_problog = fail_problog
                advice = move_predictor.logic_advice(
                    str(root),
                    "study prolog logic reasoner",
                    existing_read_paths=existing,
                    logic_mode="auto",
                    min_score=0.85,
                    timeout_ms=1200,
                )
            finally:
                move_predictor._live_logic_candidate_entries = old_live_entries
                move_predictor._run_live_swi = old_swi
                move_predictor._run_live_problog = old_problog

        self.assertEqual(calls["entries"], 1)
        self.assertEqual(calls["swi"], 1)
        self.assertEqual(advice["status"], "ok")
        self.assertEqual(advice["live_status"]["swi"]["status"], "ok")
        self.assertEqual(advice["candidates"][0]["path"], str(target))
        self.assertEqual(advice["candidates"][0]["source_layer"], "live_swi")

    def test_predict_auto_can_use_live_logic_after_baseline_reads_for_reasoner_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in (
                "CLAUDE.md", "AGENTS.md", "README.md", "pyproject.toml",
                "CMakeLists.txt",
            ):
                (root / name).write_text("x", encoding="utf-8")
            target = root / "prolog_reasoner.py"
            target.write_text("x", encoding="utf-8")

            calls = Counter()
            old_live_entries = move_predictor._live_logic_candidate_entries
            old_swi = move_predictor._run_live_swi
            old_problog = move_predictor._run_live_problog
            try:
                def fake_live_entries(_project_root, _prompt):
                    calls["entries"] += 1
                    return [{
                        "path": str(target),
                        "score": 0.9,
                        "tags": ["logic", "prolog", "reasoner"],
                        "reason": "fake live candidate",
                    }]

                def fake_swi(entries, budget_ms):
                    calls["swi"] += 1
                    return {str(target)}, {
                        "status": "ok",
                        "candidate_count": len(entries),
                        "budget_ms": budget_ms,
                    }

                def fail_problog(*_args, **_kwargs):
                    raise AssertionError("bounded auto budget should skip ProbLog here")

                move_predictor._live_logic_candidate_entries = fake_live_entries
                move_predictor._run_live_swi = fake_swi
                move_predictor._run_live_problog = fail_problog
                bundle = move_predictor.predict(
                    str(root),
                    "study prolog logic reasoner",
                    index_path=root / "missing_index.json",
                    logic_mode="auto",
                    logic_timeout_ms=1200,
                )
            finally:
                move_predictor._live_logic_candidate_entries = old_live_entries
                move_predictor._run_live_swi = old_swi
                move_predictor._run_live_problog = old_problog

        self.assertEqual(calls["entries"], 1)
        self.assertEqual(calls["swi"], 1)
        self.assertTrue(any(
            m.kind == "read" and m.payload.get("file_path") == str(target)
            for m in bundle.moves
        ))
        self.assertTrue(any(
            note == "logic auto: live used (swi=ok, problog=skipped_budget)"
            for note in bundle.notes
        ))

    def test_predict_auto_note_reports_relaxed_problog_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "probabilistic_reasoner.py"
            target.write_text("x", encoding="utf-8")

            calls = Counter()
            old_live_entries = move_predictor._live_logic_candidate_entries
            old_swi = move_predictor._run_live_swi
            old_problog = move_predictor._run_live_problog
            try:
                def fake_live_entries(_project_root, _prompt):
                    calls["entries"] += 1
                    return [{
                        "path": str(target),
                        "score": 0.92,
                        "tags": ["logic", "problog", "probability"],
                        "reason": "fake problog candidate",
                    }]

                def fake_swi(entries, budget_ms):
                    calls["swi"] += 1
                    return set(), {
                        "status": "ok",
                        "candidate_count": len(entries),
                        "budget_ms": budget_ms,
                    }

                def fake_problog(entries, budget_ms):
                    calls["problog"] += 1
                    return {str(target): 0.90}, {
                        "status": "ok",
                        "candidate_count": len(entries),
                        "budget_ms": budget_ms,
                    }

                move_predictor._live_logic_candidate_entries = fake_live_entries
                move_predictor._run_live_swi = fake_swi
                move_predictor._run_live_problog = fake_problog
                bundle = move_predictor.predict(
                    str(root),
                    "study problog probability reasoner",
                    index_path=root / "missing_index.json",
                    use_current_structure=False,
                    logic_mode="auto",
                    logic_timeout_ms=1500,
                )
            finally:
                move_predictor._live_logic_candidate_entries = old_live_entries
                move_predictor._run_live_swi = old_swi
                move_predictor._run_live_problog = old_problog

        self.assertEqual(calls["entries"], 1)
        self.assertEqual(calls["swi"], 1)
        self.assertEqual(calls["problog"], 1)
        self.assertTrue(any(
            note == (
                "logic auto: live used "
                f"(swi=ok, problog=ok, effective_timeout_ms={move_predictor._AUTO_LIVE_PROBLOG_MIN_TIMEOUT_MS})"
            )
            for note in bundle.notes
        ))

    def test_logic_advice_auto_suppresses_live_after_low_hit_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(move_predictor.AUTO_LIVE_MIN_OBSERVATIONS):
                path = root / f"live_miss_{i}.py"
                path.write_text("x", encoding="utf-8")
                first_moves_db.record_prefetch(
                    project_root=str(root),
                    session_id=f"miss-{i}",
                    prompt_sha256=f"miss-{i}",
                    intent="explore",
                    paths=[str(path)],
                    confidence=0.9,
                    path_metadata={
                        str(path): {
                            "source_layer": "live_swi",
                            "logic_mode": "auto",
                        },
                    },
                )

            old_live_entries = move_predictor._live_logic_candidate_entries
            try:
                def fail_live(*_args, **_kwargs):
                    raise AssertionError("auto should not invoke live logic")

                move_predictor._live_logic_candidate_entries = fail_live
                advice = move_predictor.logic_advice(
                    str(root),
                    "study prolog logic bridge",
                    logic_mode="auto",
                    min_score=0.85,
                    timeout_ms=2500,
                )
            finally:
                move_predictor._live_logic_candidate_entries = old_live_entries

        self.assertEqual(advice["status"], "auto_live_suppressed")
        self.assertIsNone(advice["live_status"])
        self.assertEqual(advice["auto_live_gate"]["status"], "suppressed_low_hit_rate")
        self.assertEqual(
            advice["auto_live_gate"]["observed"],
            move_predictor.AUTO_LIVE_MIN_OBSERVATIONS,
        )
        self.assertEqual(
            advice["auto_live_gate"]["lookback_days"],
            move_predictor.AUTO_LIVE_LOOKBACK_DAYS,
        )

    def test_predict_auto_suppression_not_masked_by_zero_hit_logic_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(move_predictor.AUTO_LIVE_MIN_OBSERVATIONS):
                path = root / f"live_miss_{i}.py"
                path.write_text("x", encoding="utf-8")
                first_moves_db.record_prefetch(
                    project_root=str(root),
                    session_id=f"miss-{i}",
                    prompt_sha256=f"miss-{i}",
                    intent="explore",
                    paths=[str(path)],
                    confidence=0.9,
                    path_metadata={
                        str(path): {
                            "source_layer": "live_swi",
                            "logic_mode": "auto",
                        },
                    },
                )

            old_live_entries = move_predictor._live_logic_candidate_entries
            try:
                def fail_live(*_args, **_kwargs):
                    raise AssertionError("auto should be suppressed before live logic")

                move_predictor._live_logic_candidate_entries = fail_live
                bundle = move_predictor.predict(
                    str(root),
                    "study prolog logic bridge",
                    index_path=root / "missing_index.json",
                    use_current_structure=False,
                    logic_mode="auto",
                    logic_timeout_ms=2500,
                )
            finally:
                move_predictor._live_logic_candidate_entries = old_live_entries

        self.assertTrue(any(
            note.startswith("logic auto: live suppressed by repo telemetry")
            for note in bundle.notes
        ))
        self.assertFalse(any(
            Path(m.payload.get("file_path", "")).name.startswith("live_miss_")
            and "local repo history" in str(m.reason)
            for m in bundle.moves
            if m.kind == "read"
        ))

    def test_logic_advice_auto_ignores_stale_low_hit_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(move_predictor.AUTO_LIVE_MIN_OBSERVATIONS):
                path = root / f"old_live_miss_{i}.py"
                path.write_text("x", encoding="utf-8")
                first_moves_db.record_prefetch(
                    project_root=str(root),
                    session_id=f"old-miss-{i}",
                    prompt_sha256=f"old-miss-{i}",
                    intent="explore",
                    paths=[str(path)],
                    confidence=0.9,
                    path_metadata={
                        str(path): {
                            "source_layer": "live_swi",
                            "logic_mode": "auto",
                        },
                    },
                )
            old_cutoff = (
                int(time.time())
                - (move_predictor.AUTO_LIVE_LOOKBACK_DAYS + 2) * 86400
            )
            with sqlite3.connect(root / first_moves_db.DB_FILENAME) as conn:
                conn.execute(
                    "UPDATE prefetch_path_log SET fired_at = ?, last_hit_at = NULL",
                    (old_cutoff,),
                )
            target = root / "logic_bridge.py"
            target.write_text("x", encoding="utf-8")

            calls = Counter()
            old_live_entries = move_predictor._live_logic_candidate_entries
            old_swi = move_predictor._run_live_swi
            old_problog = move_predictor._run_live_problog
            try:
                def fake_live_entries(_project_root, _prompt):
                    calls["entries"] += 1
                    return [{
                        "path": str(target),
                        "score": 0.9,
                        "tags": ["logic", "bridge"],
                        "reason": "fake live candidate",
                    }]

                def fake_swi(entries, budget_ms):
                    calls["swi"] += 1
                    return {str(target)}, {
                        "status": "ok",
                        "candidate_count": len(entries),
                        "budget_ms": budget_ms,
                    }

                def fail_problog(*_args, **_kwargs):
                    raise AssertionError("auto budget should skip ProbLog here")

                move_predictor._live_logic_candidate_entries = fake_live_entries
                move_predictor._run_live_swi = fake_swi
                move_predictor._run_live_problog = fail_problog
                advice = move_predictor.logic_advice(
                    str(root),
                    "study prolog logic bridge",
                    logic_mode="auto",
                    min_score=0.85,
                    timeout_ms=1200,
                )
            finally:
                move_predictor._live_logic_candidate_entries = old_live_entries
                move_predictor._run_live_swi = old_swi
                move_predictor._run_live_problog = old_problog

        self.assertEqual(calls["entries"], 1)
        self.assertEqual(calls["swi"], 1)
        self.assertEqual(advice["status"], "ok")
        self.assertEqual(advice["auto_live_gate"]["status"], "ok")
        self.assertEqual(advice["auto_live_gate"]["observed"], 0)
        self.assertEqual(advice["candidates"][0]["source_layer"], "live_swi")

    def test_logic_advice_auto_allows_live_when_telemetry_has_hits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hit_path = root / "live_hit.py"
            hit_path.write_text("x", encoding="utf-8")
            for i in range(move_predictor.AUTO_LIVE_MIN_OBSERVATIONS):
                path = hit_path if i == 0 else root / f"live_miss_{i}.py"
                path.write_text("x", encoding="utf-8")
                first_moves_db.record_prefetch(
                    project_root=str(root),
                    session_id=f"live-{i}",
                    prompt_sha256=f"live-{i}",
                    intent="explore",
                    paths=[str(path)],
                    confidence=0.9,
                    path_metadata={
                        str(path): {
                            "source_layer": "live_swi",
                            "logic_mode": "auto",
                        },
                    },
                )
            first_moves_db.record_hit(str(root), str(hit_path))
            target = root / "logic_bridge.py"
            target.write_text("x", encoding="utf-8")

            calls = Counter()
            old_live_entries = move_predictor._live_logic_candidate_entries
            old_swi = move_predictor._run_live_swi
            old_problog = move_predictor._run_live_problog
            try:
                def fake_live_entries(_project_root, _prompt):
                    calls["entries"] += 1
                    return [{
                        "path": str(target),
                        "score": 0.9,
                        "tags": ["logic", "bridge"],
                        "reason": "fake live candidate",
                    }]

                def fake_swi(entries, budget_ms):
                    calls["swi"] += 1
                    return {str(target)}, {
                        "status": "ok",
                        "candidate_count": len(entries),
                        "budget_ms": budget_ms,
                    }

                def fail_problog(*_args, **_kwargs):
                    raise AssertionError("auto budget should skip ProbLog here")

                move_predictor._live_logic_candidate_entries = fake_live_entries
                move_predictor._run_live_swi = fake_swi
                move_predictor._run_live_problog = fail_problog
                advice = move_predictor.logic_advice(
                    str(root),
                    "study prolog logic bridge",
                    logic_mode="auto",
                    min_score=0.85,
                    timeout_ms=1200,
                )
            finally:
                move_predictor._live_logic_candidate_entries = old_live_entries
                move_predictor._run_live_swi = old_swi
                move_predictor._run_live_problog = old_problog

        self.assertEqual(calls["entries"], 1)
        self.assertEqual(calls["swi"], 1)
        self.assertEqual(advice["status"], "ok")
        self.assertEqual(advice["auto_live_gate"]["status"], "ok")
        self.assertGreater(advice["auto_live_gate"]["hit_rate"], 0.0)
        self.assertEqual(advice["candidates"][0]["source_layer"], "live_swi")

    def test_logic_overlay_missing_file_fails_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "CLAUDE.md").write_text("x", encoding="utf-8")
            bundle = move_predictor.predict(
                str(root),
                "explore this project",
                index_path=root / "missing-index.json",
                logic_overlay_path=root / "does-not-exist.json",
                use_current_structure=False,
            )
            self.assertGreater(len(bundle.moves), 0)

    def test_logic_overlay_stale_fingerprint_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "CLAUDE.md").write_text("x", encoding="utf-8")
            target = root / "src" / "hidden_candidate.py"
            target.parent.mkdir()
            target.write_text("x", encoding="utf-8")
            overlay_path = root / "overlay.json"
            overlay_path.write_text(json.dumps({
                "version": 1,
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "repo_fingerprint": "stale-fingerprint",
                        "path_priors": [{
                            "path": str(target),
                            "score": 1.0,
                            "tags": ["logic", "overlay", "target"],
                            "reason": "offline logic overlay test",
                        }],
                    },
                },
            }), encoding="utf-8")

            bundle = move_predictor.predict(
                str(root),
                "study the logic overlay target",
                index_path=root / "missing-index.json",
                logic_overlay_path=overlay_path,
                use_logic_overlay=True,
                use_current_structure=False,
            )

            paths = [
                m.payload.get("file_path", "")
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertNotIn(str(target), paths)
            self.assertIn("logic overlay skipped: repo fingerprint mismatch", bundle.notes)

    def test_logic_overlay_rejects_dirty_fingerprint_mismatch_even_when_head_matches(self):
        old_repo_fingerprint = move_predictor._repo_fingerprint
        old_head_fingerprint = move_predictor._repo_head_fingerprint
        try:
            move_predictor._repo_fingerprint = lambda _root: "current-dirty"
            move_predictor._repo_head_fingerprint = lambda _root: "same-head"

            match = move_predictor._overlay_fingerprint_matches(
                {
                    "repo_fingerprint": "old-dirty",
                    "repo_head_fingerprint": "same-head",
                },
                "repo",
            )
        finally:
            move_predictor._repo_fingerprint = old_repo_fingerprint
            move_predictor._repo_head_fingerprint = old_head_fingerprint

        self.assertFalse(match)

    def test_predict_skips_logic_overlay_when_dirty_fingerprint_mismatches(self):
        old_repo_fingerprint = move_predictor._repo_fingerprint
        old_head_fingerprint = move_predictor._repo_head_fingerprint
        try:
            move_predictor._repo_fingerprint = lambda _root: "current-dirty"
            move_predictor._repo_head_fingerprint = lambda _root: "same-head"
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "CLAUDE.md").write_text("x", encoding="utf-8")
                target = root / "src" / "same_head_candidate.py"
                target.parent.mkdir()
                target.write_text("x", encoding="utf-8")
                overlay_path = root / "overlay.json"
                overlay_path.write_text(json.dumps({
                    "version": 1,
                    "projects": {
                        os.path.normcase(os.path.normpath(str(root))): {
                            "repo_fingerprint": "old-dirty",
                            "repo_head_fingerprint": "same-head",
                            "path_priors": [{
                                "path": str(target),
                                "score": 1.0,
                                "tags": ["logic", "overlay", "target"],
                                "reason": "same-head overlay test",
                            }],
                        },
                    },
                }), encoding="utf-8")

                bundle = move_predictor.predict(
                    str(root),
                    "study same head overlay target",
                    index_path=root / "missing-index.json",
                    logic_overlay_path=overlay_path,
                    use_logic_overlay=True,
                    use_current_structure=False,
                )
        finally:
            move_predictor._repo_fingerprint = old_repo_fingerprint
            move_predictor._repo_head_fingerprint = old_head_fingerprint

        paths = [
            m.payload.get("file_path", "")
            for m in bundle.moves
            if m.kind == "read"
        ]
        self.assertNotIn(str(target), paths)
        self.assertIn("logic overlay skipped: repo fingerprint mismatch", bundle.notes)

    def test_logic_overlay_accepts_matching_head_when_dirty_fingerprint_is_absent(self):
        old_repo_fingerprint = move_predictor._repo_fingerprint
        old_head_fingerprint = move_predictor._repo_head_fingerprint
        try:
            move_predictor._repo_fingerprint = lambda _root: None
            move_predictor._repo_head_fingerprint = lambda _root: "same-head"

            match = move_predictor._overlay_fingerprint_matches(
                {"repo_head_fingerprint": "same-head"},
                "repo",
            )
        finally:
            move_predictor._repo_fingerprint = old_repo_fingerprint
            move_predictor._repo_head_fingerprint = old_head_fingerprint

        self.assertTrue(match)

    def test_logic_overlay_rejects_suffix_only_project_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "logic_bridge.py"
            target.write_text("x", encoding="utf-8")
            project_key = os.path.normcase(os.path.normpath(str(root)))
            overlay_path = root / "overlay.json"
            overlay_path.write_text(json.dumps({
                "version": 1,
                "projects": {
                    f"stale-{project_key}": {
                        "path_priors": [{
                            "path": str(target),
                            "score": 1.0,
                            "tags": ["logic", "bridge"],
                            "reason": "wrong suffix-only project",
                        }],
                    },
                },
            }), encoding="utf-8")

            advice = move_predictor.logic_advice(
                str(root),
                "study logic bridge",
                logic_overlay_path=overlay_path,
                logic_mode="cached",
                min_score=0.85,
            )

        self.assertEqual(advice["status"], "no_overlay")
        self.assertEqual(advice["candidates"], [])

    def test_logic_overlay_rejects_mismatching_head_without_dirty_fingerprint(self):
        old_repo_fingerprint = move_predictor._repo_fingerprint
        old_head_fingerprint = move_predictor._repo_head_fingerprint
        try:
            move_predictor._repo_fingerprint = lambda _root: None
            move_predictor._repo_head_fingerprint = lambda _root: "current-head"

            match = move_predictor._overlay_fingerprint_matches(
                {"repo_head_fingerprint": "old-head"},
                "repo",
            )
        finally:
            move_predictor._repo_fingerprint = old_repo_fingerprint
            move_predictor._repo_head_fingerprint = old_head_fingerprint

        self.assertFalse(match)

    def test_logic_overlay_can_replace_low_confidence_when_read_cap_is_full(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            for name in (
                "CLAUDE.md",
                "AGENTS.md",
                "README.md",
                "CMakeLists.txt",
            ):
                (root / name).write_text("x", encoding="utf-8")
            for i in range(30):
                (src / f"common_logic_{i}.py").write_text("x", encoding="utf-8")
            target = src / "hidden_candidate.py"
            target.write_text("x", encoding="utf-8")
            overlay_path = root / "overlay.json"
            overlay_path.write_text(json.dumps({
                "version": 1,
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "path_priors": [{
                            "path": str(target),
                            "score": 1.0,
                            "tags": ["logic", "overlay", "target"],
                            "reason": "offline logic overlay test",
                        }],
                    },
                },
            }), encoding="utf-8")

            bundle = move_predictor.predict(
                str(root),
                "study common logic overlay target",
                index_path=root / "missing-index.json",
                logic_overlay_path=overlay_path,
                use_logic_overlay=True,
            )

            read_paths = [
                m.payload.get("file_path", "")
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertLessEqual(len(read_paths), move_predictor.MAX_FILE_READS)
            self.assertIn(str(target), read_paths)

    def test_move_predictor_cli_can_opt_into_logic_overlay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "CLAUDE.md").write_text("x", encoding="utf-8")
            target = root / "src" / "hidden_cli_candidate.py"
            target.parent.mkdir()
            target.write_text("x", encoding="utf-8")
            overlay_path = root / "overlay.json"
            overlay_path.write_text(json.dumps({
                "version": 1,
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "path_priors": [{
                            "path": str(target),
                            "score": 1.0,
                            "tags": ["logic", "overlay", "target"],
                            "reason": "offline logic overlay test",
                        }],
                    },
                },
            }), encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    str(_SRC / "move_predictor.py"),
                    "--project-root", str(root),
                    "--message", "study logic overlay target",
                    "--index-path", str(root / "missing-index.json"),
                    "--logic-overlay-path", str(overlay_path),
                    "--use-logic-overlay",
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )

            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            paths = {
                move.get("payload", {}).get("file_path")
                for move in data["moves"]
                if move.get("kind") == "read"
            }
            self.assertIn(str(target), paths)

    def test_logic_overlay_builder_handles_synthetic_corpus(self):
        sys.path.insert(0, str(_SCRIPTS))
        import build_first_moves_logic_overlay as logic_builder  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "proj"
            project.mkdir()
            header = str(project / "src" / "logic" / "problog_bridge.h")
            impl = str(project / "src" / "logic" / "problog_bridge.cpp")
            corpus = root / "corpus.jsonl"
            corpus.write_text(
                json.dumps({
                    "project_root": str(project),
                    "tool_calls": [
                        {"name": "Read", "input": {"file_path": header}},
                        {"name": "Read", "input": {"file_path": impl}},
                    ],
                }) + "\n",
                encoding="utf-8",
            )
            index = root / "index.json"
            index.write_text(json.dumps({
                "top_reads_per_project": {
                    str(project): [
                        {"path": header, "count": 4},
                        {"path": impl, "count": 3},
                    ],
                },
            }), encoding="utf-8")
            cooccur = root / "cooccur.json"
            cooccur.write_text(json.dumps({
                os.path.normcase(os.path.normpath(header)): [
                    {"partner": impl, "count": 3},
                ],
            }), encoding="utf-8")

            overlay = logic_builder.build_overlay(
                corpus,
                index,
                cooccur,
                max_projects=1,
                max_candidates=8,
                swi_timeout_seconds=2,
                problog_timeout_seconds=2,
            )

            self.assertEqual(overlay["version"], 1)
            project_overlay = overlay["projects"][os.path.normcase(os.path.normpath(str(project)))]
            self.assertTrue(project_overlay["path_priors"])
            self.assertIn("repo_fingerprint", project_overlay)
            self.assertIn("repo_head_fingerprint", project_overlay)
            self.assertIn("swi", project_overlay["logic_reasons"])
            self.assertIn("problog", project_overlay["logic_reasons"])
            paths = {entry["path"] for entry in project_overlay["path_priors"]}
            self.assertIn(os.path.normcase(os.path.normpath(header)), paths)
            self.assertIn(os.path.normcase(os.path.normpath(impl)), paths)

    def test_logic_overlay_builder_timeout_helpers_honor_env_override(self):
        sys.path.insert(0, str(_SCRIPTS))
        import build_first_moves_logic_overlay as logic_builder  # type: ignore

        old_swi = os.environ.get("WIZARD_FIRST_MOVES_LOGIC_REFRESH_SWI_TIMEOUT_SECONDS")
        old_problog = os.environ.get("WIZARD_FIRST_MOVES_LOGIC_REFRESH_PROBLOG_TIMEOUT_SECONDS")
        try:
            os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_SWI_TIMEOUT_SECONDS"] = "42"
            os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_PROBLOG_TIMEOUT_SECONDS"] = "19"
            self.assertEqual(logic_builder._default_swi_timeout_seconds(), 42)
            self.assertEqual(logic_builder._default_problog_timeout_seconds(), 19)
            os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_SWI_TIMEOUT_SECONDS"] = "0"
            os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_PROBLOG_TIMEOUT_SECONDS"] = "bad"
            self.assertEqual(logic_builder._default_swi_timeout_seconds(), 1)
            self.assertEqual(logic_builder._default_problog_timeout_seconds(), 10)
        finally:
            if old_swi is None:
                os.environ.pop("WIZARD_FIRST_MOVES_LOGIC_REFRESH_SWI_TIMEOUT_SECONDS", None)
            else:
                os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_SWI_TIMEOUT_SECONDS"] = old_swi
            if old_problog is None:
                os.environ.pop("WIZARD_FIRST_MOVES_LOGIC_REFRESH_PROBLOG_TIMEOUT_SECONDS", None)
            else:
                os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_PROBLOG_TIMEOUT_SECONDS"] = old_problog

    def test_logic_overlay_builder_can_use_fresh_project_root(self):
        sys.path.insert(0, str(_SCRIPTS))
        import build_first_moves_logic_overlay as logic_builder  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "refactored_repo"
            logic = project / "src" / "logic"
            logic.mkdir(parents=True)
            c_core = project / "c_core" / "src"
            c_core.mkdir(parents=True)
            fresh = logic / "fresh_problog_bridge.cpp"
            fresh_c_core = c_core / "fresh_prolog_runtime.cpp"
            fresh.write_text("x", encoding="utf-8")
            fresh_c_core.write_text("x", encoding="utf-8")
            (project / "README.md").write_text("x", encoding="utf-8")
            corpus = root / "corpus.jsonl"
            corpus.write_text("", encoding="utf-8")
            index = root / "index.json"
            index.write_text(json.dumps({"top_reads_per_project": {}}), encoding="utf-8")
            cooccur = root / "cooccur.json"
            cooccur.write_text("{}", encoding="utf-8")

            overlay = logic_builder.build_overlay(
                corpus,
                index,
                cooccur,
                max_projects=1,
                max_candidates=8,
                project_roots=[project],
                swi_timeout_seconds=2,
                problog_timeout_seconds=2,
            )

            self.assertEqual(overlay["stats"]["fresh_projects_added"], 1)
            project_overlay = overlay["projects"][os.path.normcase(os.path.normpath(str(project)))]
            paths = {entry["path"] for entry in project_overlay["path_priors"]}
            self.assertIn(os.path.normcase(os.path.normpath(str(fresh))), paths)
            self.assertIn(os.path.normcase(os.path.normpath(str(fresh_c_core))), paths)

    def test_logic_overlay_builder_dedupes_relative_and_absolute_candidates(self):
        sys.path.insert(0, str(_SCRIPTS))
        import build_first_moves_logic_overlay as logic_builder  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "repo"
            src = project / "src"
            src.mkdir(parents=True)
            target = src / "problog_bridge.cpp"
            target.write_text("x", encoding="utf-8")
            corpus = root / "corpus.jsonl"
            corpus.write_text("", encoding="utf-8")
            index = root / "index.json"
            index.write_text(json.dumps({
                "top_reads_per_project": {
                    str(project): [
                        {"path": "src/problog_bridge.cpp", "count": 4},
                    ],
                },
            }), encoding="utf-8")
            cooccur = root / "cooccur.json"
            cooccur.write_text("{}", encoding="utf-8")

            overlay = logic_builder.build_overlay(
                corpus,
                index,
                cooccur,
                max_projects=1,
                max_candidates=8,
                project_roots=[project],
                swi_timeout_seconds=2,
                problog_timeout_seconds=2,
            )

        self.assertEqual(overlay["stats"]["fresh_projects_added"], 0)
        project_overlay = overlay["projects"][os.path.normcase(os.path.normpath(str(project)))]
        matching = [
            entry for entry in project_overlay["path_priors"]
            if Path(entry["path"]).name == "problog_bridge.cpp"
        ]
        self.assertEqual(len(matching), 1)
        self.assertEqual(
            matching[0]["path"],
            os.path.normcase(os.path.normpath(str(target))),
        )
        self.assertIn("problog", matching[0]["tags"])
        self.assertIn("bridge", matching[0]["tags"])
        self.assertNotIn("users", matching[0]["tags"])
        self.assertFalse(any(":" in tag for tag in matching[0]["tags"]))

    def test_logic_overlay_builder_output_is_consumed_by_cached_predictor(self):
        sys.path.insert(0, str(_SCRIPTS))
        import build_first_moves_logic_overlay as logic_builder  # type: ignore

        old_swi = logic_builder._run_swi
        old_problog = logic_builder._run_problog
        try:
            def fake_swi(_project, candidates, _swipl, *, timeout_seconds):
                return {candidates[0]}, {"status": "ok"}

            def fake_problog(_project, candidates, *, timeout_seconds):
                return {candidates[0]: 0.90}, {"status": "ok"}

            logic_builder._run_swi = fake_swi
            logic_builder._run_problog = fake_problog
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                project = root / "repo"
                target = project / "src" / "logic" / "problog_bridge.cpp"
                target.parent.mkdir(parents=True)
                target.write_text("x", encoding="utf-8")
                corpus = root / "corpus.jsonl"
                corpus.write_text("", encoding="utf-8")
                index = root / "index.json"
                index.write_text(json.dumps({
                    "top_reads_per_project": {
                        str(project): [
                            {"path": "src/logic/problog_bridge.cpp", "count": 5},
                        ],
                    },
                }), encoding="utf-8")
                cooccur = root / "cooccur.json"
                cooccur.write_text("{}", encoding="utf-8")

                overlay = logic_builder.build_overlay(
                    corpus,
                    index,
                    cooccur,
                    max_projects=1,
                    max_candidates=4,
                    swi_timeout_seconds=1,
                    problog_timeout_seconds=1,
                )
                overlay_path = root / "overlay.json"
                overlay_path.write_text(json.dumps(overlay), encoding="utf-8")

                bundle = move_predictor.predict(
                    str(project),
                    "study problog bridge logic",
                    index_path=root / "missing_index.json",
                    logic_overlay_path=overlay_path,
                    use_current_structure=False,
                    use_logic_overlay=True,
                    logic_mode="cached",
                    logic_overlay_min_score=0.5,
                )
        finally:
            logic_builder._run_swi = old_swi
            logic_builder._run_problog = old_problog

        self.assertIn("logic overlay: 1 candidate(s)", bundle.notes)
        cached_reads = [
            move for move in bundle.moves
            if move.kind == "read"
            and move.payload.get("source_layer") == "cached_overlay"
        ]
        self.assertEqual(len(cached_reads), 1)
        self.assertEqual(cached_reads[0].payload.get("file_path"), str(target))

    def test_logic_overlay_builder_uses_shared_runtime_fingerprints(self):
        sys.path.insert(0, str(_SCRIPTS))
        import build_first_moves_logic_overlay as logic_builder  # type: ignore

        old_predictor_module = logic_builder._MOVE_PREDICTOR_MODULE
        old_db_module = logic_builder._FIRST_MOVES_DB_MODULE
        old_predictor_repo_fingerprint = move_predictor._repo_fingerprint
        old_predictor_head_fingerprint = move_predictor._repo_head_fingerprint
        old_repo_fingerprint = first_moves_db._repo_fingerprint
        old_head_fingerprint = first_moves_db._repo_head_fingerprint
        try:
            logic_builder._MOVE_PREDICTOR_MODULE = None
            logic_builder._FIRST_MOVES_DB_MODULE = None
            move_predictor._repo_fingerprint = (
                lambda root: f"predictor-fingerprint:{Path(root).name}"
            )
            move_predictor._repo_head_fingerprint = (
                lambda root: f"predictor-head:{Path(root).name}"
            )
            first_moves_db._repo_fingerprint = (
                lambda root: f"db-fingerprint:{Path(root).name}"
            )
            first_moves_db._repo_head_fingerprint = (
                lambda root: f"db-head:{Path(root).name}"
            )
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self.assertEqual(
                    logic_builder._repo_fingerprint(str(root)),
                    f"predictor-fingerprint:{root.name}",
                )
                self.assertEqual(
                    logic_builder._repo_head_fingerprint(str(root)),
                    f"predictor-head:{root.name}",
                )

                logic_builder._MOVE_PREDICTOR_MODULE = False
                logic_builder._FIRST_MOVES_DB_MODULE = None
                self.assertEqual(
                    logic_builder._repo_fingerprint(str(root)),
                    f"db-fingerprint:{root.name}",
                )
                self.assertEqual(
                    logic_builder._repo_head_fingerprint(str(root)),
                    f"db-head:{root.name}",
                )
        finally:
            logic_builder._MOVE_PREDICTOR_MODULE = old_predictor_module
            logic_builder._FIRST_MOVES_DB_MODULE = old_db_module
            move_predictor._repo_fingerprint = old_predictor_repo_fingerprint
            move_predictor._repo_head_fingerprint = old_predictor_head_fingerprint
            first_moves_db._repo_fingerprint = old_repo_fingerprint
            first_moves_db._repo_head_fingerprint = old_head_fingerprint

    def test_logic_overlay_builder_scores_joint_logic_above_runtime_minimum(self):
        sys.path.insert(0, str(_SCRIPTS))
        import build_first_moves_logic_overlay as logic_builder  # type: ignore

        old_swi = logic_builder._run_swi
        old_problog = logic_builder._run_problog
        try:
            def fake_swi(_project, candidates, _swipl, *, timeout_seconds):
                return {candidates[0]}, {"status": "ok"}

            def fake_problog(_project, candidates, *, timeout_seconds):
                return {candidates[0]: 0.90}, {"status": "ok"}

            logic_builder._run_swi = fake_swi
            logic_builder._run_problog = fake_problog
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                project = root / "proj"
                project.mkdir()
                target = project / "src" / "logic_bridge.py"
                target.parent.mkdir(parents=True)
                target.write_text("x", encoding="utf-8")
                corpus = root / "corpus.jsonl"
                corpus.write_text("", encoding="utf-8")
                index = root / "index.json"
                index.write_text(json.dumps({
                    "top_reads_per_project": {
                        str(project): [{"path": str(target), "count": 1}],
                    },
                }), encoding="utf-8")
                cooccur = root / "cooccur.json"
                cooccur.write_text("{}", encoding="utf-8")

                overlay = logic_builder.build_overlay(
                    corpus,
                    index,
                    cooccur,
                    max_projects=1,
                    max_candidates=4,
                    swi_timeout_seconds=1,
                    problog_timeout_seconds=1,
                )
        finally:
            logic_builder._run_swi = old_swi
            logic_builder._run_problog = old_problog

        project_overlay = overlay["projects"][os.path.normcase(os.path.normpath(str(project)))]
        top = project_overlay["path_priors"][0]
        self.assertEqual(top["path"], os.path.normcase(os.path.normpath(str(target))))
        self.assertGreaterEqual(top["score"], move_predictor.DEFAULT_LOGIC_OVERLAY_MIN_SCORE)

    def test_replay_logic_sweep_score_parser(self):
        sys.path.insert(0, str(_SCRIPTS))
        import ab_test_first_moves  # type: ignore

        self.assertEqual(
            ab_test_first_moves._parse_float_list("0.65, 0.85,,0.95"),
            [0.65, 0.85, 0.95],
        )

    def test_replay_logic_sweep_report_renderer(self):
        sys.path.insert(0, str(_SCRIPTS))
        import ab_test_first_moves  # type: ignore

        report = ab_test_first_moves.render_logic_sweep_report({
            "corpus": "corpus.jsonl",
            "logic_overlay": "overlay.json",
            "rows": [{
                "logic_overlay_min_score": 0.85,
                "logic_overlay_max_additions": 1,
                "predicted_reads_total": 10,
                "predicted_hits_in_first10": 2,
                "hit_rate_pred": 0.2,
                "recall_among_observed": 0.1,
                "logic_overlay_reads_total": 3,
                "logic_overlay_hits_in_first10": 1,
                "logic_overlay_hit_rate": 1 / 3,
            }],
        })

        self.assertIn("# first_moves Logic Overlay Threshold Sweep", report)
        self.assertIn("| 0.85 | 1 | 10 | 2 | 0.2000 | 0.1000 | 3 | 1 | 0.3333 |", report)

    def test_evaluate_quality_collect_keeps_all_cases_in_each_mode(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            roots = [Path(tmp) / "repo_a", Path(tmp) / "repo_b"]
            for root in roots:
                root.mkdir()
            fake_cases = [
                {
                    "name": f"case_{i}",
                    "root": root,
                    "prompt": "study this repo",
                    "expected": ["README.md"],
                    "direct_notes": "synthetic",
                }
                for i, root in enumerate(roots)
            ]
            calls = []

            def fake_predictor_reads(root, prompt, **kwargs):
                calls.append((Path(root).name, kwargs.get("logic_mode"), kwargs.get("topic_shards")))
                return {"moves": []}, ["README.md"]

            old_cases = eval_quality.CASES
            old_predictor_reads = eval_quality.predictor_reads
            try:
                eval_quality.CASES = fake_cases
                eval_quality.predictor_reads = fake_predictor_reads

                compared = eval_quality.collect(compare_modes=True, logic_timeout_ms=123)
                plain = eval_quality.collect(compare_modes=False)
            finally:
                eval_quality.CASES = old_cases
                eval_quality.predictor_reads = old_predictor_reads

        self.assertEqual(len(compared), 2)
        self.assertEqual([row["name"] for row in compared], ["case_0", "case_1"])
        self.assertTrue(all(len(row["lanes"]) == 5 for row in compared))
        self.assertEqual(len(plain), 2)
        self.assertTrue(all([lane["name"] for lane in row["lanes"]] == ["selected"] for row in plain))
        self.assertIn(("repo_a", "live_bounded", "auto"), calls)
        self.assertIn(("repo_b", "off", "auto"), calls)

    def test_evaluate_quality_load_external_cases_manifest(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "cases.json"
            manifest.write_text(json.dumps({
                "cases": [{
                    "name": "synthetic",
                    "root": "relative_repo",
                    "prompt": "study",
                    "expected": "README.md",
                    "avoid": "bad.py",
                    "tags": ["unit"],
                    "direct_notes": "note",
                }]
            }), encoding="utf-8")

            cases = eval_quality.load_external_cases(manifest)

        self.assertEqual(cases[0]["name"], "synthetic")
        self.assertEqual(cases[0]["root"], eval_quality.REPO / "relative_repo")
        self.assertEqual(cases[0]["expected"], ["README.md"])
        self.assertEqual(cases[0]["avoid"], ["bad.py"])
        self.assertEqual(cases[0]["tags"], ["unit"])

    def test_evaluate_quality_load_external_cases_falls_back_to_builtin(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            fake_cases = [{
                "name": "fallback",
                "root": root,
                "prompt": "study",
                "expected": ["README.md"],
            }]
            old_cases = eval_quality.CASES
            try:
                eval_quality.CASES = fake_cases
                cases = eval_quality.load_external_cases(Path(tmp) / "missing.json")
            finally:
                eval_quality.CASES = old_cases

        self.assertEqual(cases[0]["name"], "fallback")
        self.assertEqual(cases[0]["root"], root)
        self.assertEqual(cases[0]["expected"], ["README.md"])

    def test_evaluate_quality_collect_fresh_structure_lane_disables_history(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            fake_cases = [{
                "name": "case",
                "root": root,
                "prompt": "study",
                "expected": ["README.md"],
                "avoid": ["bad.py"],
            }]
            calls = []

            def fake_predictor_reads(root, prompt, **kwargs):
                calls.append(kwargs)
                return {"moves": [], "notes": []}, ["README.md"]

            old_predictor_reads = eval_quality.predictor_reads
            try:
                eval_quality.predictor_reads = fake_predictor_reads
                rows = eval_quality.collect(
                    cases=fake_cases,
                    compare_modes=True,
                    fresh_structure_only=True,
                )
            finally:
                eval_quality.predictor_reads = old_predictor_reads

        self.assertEqual([lane["name"] for lane in rows[0]["lanes"]], ["fresh_structure"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["logic_mode"], "off")
        self.assertEqual(calls[0]["topic_shards"], "off")
        self.assertTrue(calls[0]["use_current_structure"])
        self.assertTrue(calls[0]["disable_local_history"])
        self.assertEqual(Path(calls[0]["index_path"]).name, "missing_first_moves_index.json")

    def test_evaluate_quality_summary_categorizes_misses(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        results = [{
            "name": "synthetic",
            "root": Path("repo"),
            "expected": [
                "src/logic/problog_bridge.h",
                "src/logic/problog_bridge.cpp",
                "mempalace/backends/chroma.py",
                "tests/cpp/test_analysis_ranking.cpp",
            ],
            "lanes": [{
                "name": "selected",
                "predictor": {"moves": []},
                "hits": ["src/logic/problog_bridge.h"],
                "misses": [
                    "src/logic/problog_bridge.cpp",
                    "mempalace/backends/chroma.py",
                    "tests/cpp/test_analysis_ranking.cpp",
                ],
                "elapsed_ms": 7,
                "miss_categories": {
                    "interface-implementation-pair": 1,
                    "backend-sibling": 1,
                    "test-counterpart": 1,
                },
            }],
        }]

        summary = eval_quality.summarize_results(results)
        report = eval_quality.render_predictor(results)

        self.assertEqual(summary[0]["hits"], 1)
        self.assertEqual(summary[0]["miss_categories"]["backend-sibling"], 1)
        self.assertIn("## Direct-Analysis Summary", report)
        self.assertIn("backend-sibling: 1", report)

    def test_evaluate_quality_summary_reports_avoid_and_external_logic_hits(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            results = [{
                "name": "synthetic",
                "root": root,
                "expected": ["README.md"],
                "avoid": ["bad.py"],
                "lanes": [{
                    "name": "selected",
                    "predictor": {
                        "moves": [{
                            "kind": "read",
                            "payload": {
                                "file_path": str(root / "README.md"),
                                "source_layer": "live_problog",
                                "logic_mode": "auto",
                            },
                            "confidence": 0.9,
                            "reason": "logic advice",
                        }],
                        "notes": ["logic auto: 1 candidate(s), live used"],
                    },
                    "hits": ["README.md"],
                    "misses": [],
                    "avoid_hits": ["bad.py"],
                    "elapsed_ms": 7,
                }],
            }]

            summary = eval_quality.summarize_results(results)
            report = eval_quality.render_predictor(results)

        self.assertEqual(summary[0]["avoid_hit_count"], 1)
        self.assertEqual(summary[0]["logic_predicted_reads"], 1)
        self.assertEqual(summary[0]["live_logic_predicted_reads"], 1)
        self.assertEqual(summary[0]["logic_hits"], 1)
        self.assertEqual(summary[0]["logic_additions"], 1)
        self.assertEqual(summary[0]["live_logic_runs"], 1)
        self.assertIn("Avoid hits: `bad.py`", report)
        self.assertIn("| synthetic | selected | 1/1 (100.0%) | `bad.py` | 1/1 | 1 |", report)

    def test_evaluate_quality_gate_checks_coverage_and_avoid_hits(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        rows = [{"coverage": 0.5, "avoid_hit_count": 0}]
        self.assertTrue(eval_quality.quality_gate_failed(rows, 0.75, fail_on_avoid=False))
        self.assertFalse(eval_quality.quality_gate_failed(rows, 0.5, fail_on_avoid=False))
        self.assertTrue(
            eval_quality.quality_gate_failed(
                [{"coverage": 1.0, "avoid_hit_count": 1}],
                None,
                fail_on_avoid=True,
            )
        )
        self.assertFalse(
            eval_quality.quality_gate_failed(
                [{"coverage": 1.0, "avoid_hit_count": 1}],
                None,
                fail_on_avoid=False,
            )
        )

    def test_evaluate_quality_main_applies_quality_gate(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        results = [{
            "name": "synthetic",
            "root": Path("repo"),
            "expected": ["README.md"],
            "avoid": ["bad.py"],
            "lanes": [{
                "name": "selected",
                "predictor": {"moves": []},
                "hits": ["README.md"],
                "misses": [],
                "avoid_hits": ["bad.py"],
                "elapsed_ms": 1,
            }],
        }]
        old_collect = eval_quality.collect
        old_historical_sample = eval_quality.historical_sample
        try:
            eval_quality.collect = lambda **_kwargs: results
            eval_quality.historical_sample = lambda *_args, **_kwargs: []
            output = StringIO()
            with redirect_stdout(output):
                failed = eval_quality.main(["--fail-under", "1.0"])
            with redirect_stdout(output):
                passed = eval_quality.main(["--fail-under", "1.0", "--no-fail-on-avoid"])
        finally:
            eval_quality.collect = old_collect
            eval_quality.historical_sample = old_historical_sample

        self.assertEqual(failed, 1)
        self.assertEqual(passed, 0)

    def test_predict_backend_sibling_helper_discovers_directory_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backends = root / "mempalace" / "backends"
            backends.mkdir(parents=True)
            (root / "CLAUDE.md").write_text("x", encoding="utf-8")
            (root / "README.md").write_text("x", encoding="utf-8")
            (root / "pyproject.toml").write_text("x", encoding="utf-8")
            (backends / "base.py").write_text("x", encoding="utf-8")
            (backends / "chroma.py").write_text("x", encoding="utf-8")

            bundle = move_predictor.PredictionBundle()
            bundle.moves.extend([
                move_predictor.Move(
                    kind="read",
                    payload={"file_path": str(root / "CLAUDE.md")},
                    confidence=0.95,
                    reason="project baseline (CLAUDE.md)",
                ),
                move_predictor.Move(
                    kind="read",
                    payload={"file_path": str(backends / "chroma.py")},
                    confidence=0.84,
                    reason="current memory MCP server entrypoint",
                ),
            ])
            seen_paths = {
                move_predictor._path_key(str(root / "CLAUDE.md")),
                move_predictor._path_key(str(backends / "chroma.py")),
            }

            added = move_predictor._add_backend_sibling_reads(
                bundle,
                seen_paths,
                [backends / "chroma.py"],
                ["memory", "retrieval"],
            )

            rel_paths = [
                Path(m.payload.get("file_path", "")).resolve().relative_to(root.resolve()).as_posix()
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertGreaterEqual(added, 1)
            self.assertIn("mempalace/backends/base.py", rel_paths)

    def test_predict_backend_contract_reads_without_current_structure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backends = root / "mempalace" / "backends"
            backends.mkdir(parents=True)
            (root / "CLAUDE.md").write_text("x", encoding="utf-8")
            (root / "README.md").write_text("x", encoding="utf-8")
            (root / "pyproject.toml").write_text("x", encoding="utf-8")
            (backends / "base.py").write_text("x", encoding="utf-8")
            (backends / "chroma.py").write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                str(root),
                "Study this repo and identify the core memory store, ingestion/retrieval architecture, hooks/plugins, and the first files an agent should read before making changes.",
                logic_mode="off",
                topic_shards="auto",
                use_current_structure=False,
            )

            rel_paths = {
                Path(m.payload.get("file_path", "")).resolve().relative_to(root.resolve()).as_posix()
                for m in bundle.moves
                if m.kind == "read" and m.payload.get("file_path")
            }
            self.assertIn("mempalace/backends/base.py", rel_paths)
            self.assertIn("mempalace/backends/chroma.py", rel_paths)

    def test_live_logic_candidate_entries_rank_backend_contract_before_test_file(self):
        prompt_tokens = set(move_predictor._distinctive_tokens(
            "Study this repo and identify the core memory store, "
            "ingestion/retrieval architecture, hooks/plugins, and the "
            "first files an agent should read before making changes.",
            limit=24,
        ))
        backend_entry = {
            "path": "src/mempalace/backends/base.py",
            "tags": ["backend", "base", "implementation"],
        }
        test_entry = {
            "path": "tests/test_hooks_cli.py",
            "tags": ["test", "hooks", "implementation"],
        }
        self.assertGreater(
            move_predictor._logic_prompt_match(backend_entry, prompt_tokens),
            move_predictor._logic_prompt_match(test_entry, prompt_tokens),
        )

    def test_evaluate_quality_writes_historical_doc_with_full_compare_run(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            direct_out = root / "direct.md"
            predictor_out = root / "predictor.md"
            historical_out = root / "historical.md"

            old_collect = eval_quality.collect
            old_historical_sample = eval_quality.historical_sample
            try:
                eval_quality.collect = lambda **_kwargs: []
                eval_quality.historical_sample = lambda *_args, **_kwargs: [{
                    "lane": "baseline",
                    "sessions": 1,
                    "predicted_reads": 2,
                    "hits": 1,
                    "precision": 0.5,
                    "recall": 1.0,
                    "avg_elapsed_ms": 7.0,
                    "logic_additions": 0,
                    "logic_hits": 0,
                    "live_logic_runs": 0,
                    "live_logic_hits": 0,
                    "timeouts": 0,
                }]

                rc = eval_quality.main([
                    "--write-docs",
                    "--historical-sample", "1",
                    "--direct-out", str(direct_out),
                    "--predictor-out", str(predictor_out),
                    "--historical-out", str(historical_out),
                ])
            finally:
                eval_quality.collect = old_collect
                eval_quality.historical_sample = old_historical_sample

            self.assertEqual(rc, 0)
            self.assertTrue(direct_out.exists())
            self.assertTrue(predictor_out.exists())
            historical = historical_out.read_text(encoding="utf-8")
            self.assertIn("## Historical Sample", historical)
            self.assertIn("Logic adds", historical)
            self.assertIn("Logic hits", historical)
            self.assertIn("Live runs", historical)
            self.assertIn("Live hits", historical)
            self.assertIn("Relaxed budgets", historical)
            self.assertIn("Avg effective timeout ms", historical)
            self.assertIn("Auto live cap skips", historical)
            self.assertIn("Run config:", historical)
            self.assertIn("effective auto-live `10`", historical)
            self.assertNotIn("### Logic Source Quality", historical)
            self.assertNotIn("## Direct-Analysis Summary", historical)

    def test_evaluate_quality_historical_only_stdout_skips_direct_header(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        old_collect = eval_quality.collect
        old_historical_sample = eval_quality.historical_sample
        try:
            def fail_collect(**_kwargs):
                raise AssertionError("historical-only should not collect direct cases")

            eval_quality.collect = fail_collect
            eval_quality.historical_sample = lambda *_args, **_kwargs: [{
                "lane": "baseline",
                "sessions": 1,
                "predicted_reads": 2,
                "hits": 1,
                "precision": 0.5,
                "recall": 1.0,
                "avg_elapsed_ms": 7.0,
                "logic_additions": 0,
                "logic_hits": 0,
                "live_logic_runs": 0,
                "live_logic_hits": 0,
                "relaxed_budget_runs": 0,
                "avg_effective_timeout_ms": 0.0,
                "auto_live_cap_skips": 0,
                "timeouts": 0,
            }]

            output = StringIO()
            with redirect_stdout(output):
                rc = eval_quality.main([
                    "--historical-only",
                    "--historical-sample", "1",
                ])
        finally:
            eval_quality.collect = old_collect
            eval_quality.historical_sample = old_historical_sample

        text = output.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("## Historical Sample", text)
        self.assertNotIn("# first_moves Direct Repo Analysis", text)

    def test_evaluate_quality_historical_only_summary_out_contains_rows(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        historical_row = {
            "lane": "baseline",
            "sessions": 1,
            "predicted_reads": 2,
            "hits": 1,
            "precision": 0.5,
            "recall": 1.0,
            "avg_elapsed_ms": 7.0,
            "logic_additions": 0,
            "logic_hits": 0,
            "live_logic_runs": 0,
            "live_logic_hits": 0,
            "relaxed_budget_runs": 0,
            "avg_effective_timeout_ms": 0.0,
            "auto_live_cap_skips": 0,
            "timeouts": 0,
        }

        old_collect = eval_quality.collect
        old_historical_sample = eval_quality.historical_sample
        try:
            def fail_collect(**_kwargs):
                raise AssertionError("historical-only should not collect direct cases")

            eval_quality.collect = fail_collect
            eval_quality.historical_sample = lambda *_args, **_kwargs: [historical_row]
            with tempfile.TemporaryDirectory() as tmp:
                summary_out = Path(tmp) / "summary.json"
                output = StringIO()
                with redirect_stdout(output):
                    rc = eval_quality.main([
                        "--historical-only",
                        "--historical-sample", "1",
                        "--summary-out", str(summary_out),
                    ])
                payload = json.loads(summary_out.read_text(encoding="utf-8"))
        finally:
            eval_quality.collect = old_collect
            eval_quality.historical_sample = old_historical_sample

        self.assertEqual(rc, 0)
        self.assertEqual(payload["historical_sample"], [historical_row])
        self.assertEqual(payload["historical_lanes"], list(eval_quality.HISTORICAL_LANES))
        self.assertEqual(payload["historical_logic_quality"]["logic_predicted_reads"], 0)
        self.assertEqual(payload["historical_logic_quality"]["live_logic_predicted_reads"], 0)
        self.assertEqual(payload["historical_config"]["sample_limit"], 1)
        self.assertEqual(payload["historical_config"]["live_limit"], 10)
        self.assertIsNone(payload["historical_config"]["auto_live_limit"])
        self.assertEqual(payload["historical_config"]["effective_auto_live_limit"], 10)
        self.assertEqual(
            payload["historical_config"]["historical_lanes"],
            list(eval_quality.HISTORICAL_LANES),
        )
        self.assertEqual(
            Path(payload["historical_config"]["corpus"]).name,
            "first_moves_corpus.jsonl",
        )
        self.assertNotIn("historical_scope", payload)

    def test_evaluate_quality_historical_summary_out_contains_scope(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        row = {
            "lane": "auto",
            "sessions": 1,
            "predicted_reads": 2,
            "hits": 1,
            "precision": 0.5,
            "recall": 1.0,
            "avg_elapsed_ms": 7.0,
            "logic_additions": 0,
            "logic_hits": 0,
            "live_logic_runs": 0,
            "live_logic_hits": 0,
            "relaxed_budget_runs": 0,
            "avg_effective_timeout_ms": 0.0,
            "auto_live_cap_skips": 0,
            "timeouts": 0,
        }
        old_collect = eval_quality.collect
        old_historical_sample = eval_quality.historical_sample
        try:
            eval_quality.collect = lambda **_kwargs: []
            eval_quality.historical_sample = lambda *_args, **_kwargs: [row]
            with tempfile.TemporaryDirectory() as tmp:
                summary_out = Path(tmp) / "summary.json"
                output = StringIO()
                with redirect_stdout(output):
                    rc = eval_quality.main([
                        "--historical-only",
                        "--historical-sample", "1",
                        "--historical-lanes", "auto",
                        "--historical-live-limit", "7",
                        "--historical-auto-live-limit", "3",
                        "--logic-timeout-ms", "2345",
                        "--summary-out", str(summary_out),
                    ])
                payload = json.loads(summary_out.read_text(encoding="utf-8"))
        finally:
            eval_quality.collect = old_collect
            eval_quality.historical_sample = old_historical_sample

        self.assertEqual(rc, 0)
        self.assertEqual(payload["historical_scope"], "Filtered to historical lane(s): `auto`.")
        self.assertEqual(payload["historical_lanes"], ["auto"])
        self.assertEqual(payload["historical_logic_quality"]["logic_predicted_reads"], 0)
        self.assertEqual(payload["historical_config"]["historical_lanes"], ["auto"])
        self.assertEqual(payload["historical_config"]["live_limit"], 7)
        self.assertEqual(payload["historical_config"]["auto_live_limit"], 3)
        self.assertEqual(payload["historical_config"]["effective_auto_live_limit"], 3)
        self.assertEqual(payload["historical_config"]["logic_timeout_ms"], 2345)

    def test_evaluate_quality_summary_payload_combines_direct_and_historical(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        historical_rows = [{
            "lane": "baseline",
            "sessions": 1,
            "predicted_reads": 2,
            "hits": 1,
        }]
        results = [{
            "name": "synthetic",
            "root": Path("repo"),
            "expected": ["src/main.py"],
            "lanes": [{
                "name": "selected",
                "predictor": {"moves": []},
                "hits": ["src/main.py"],
                "misses": [],
                "elapsed_ms": 7,
            }],
        }]

        payload = eval_quality.summary_payload(results, historical_rows)

        self.assertEqual(payload["historical_sample"], historical_rows)
        self.assertIn("historical_logic_quality", payload)
        self.assertEqual(payload["historical_logic_quality"]["logic_predicted_reads"], 0)
        self.assertEqual(payload["direct_analysis"][0]["repo"], "synthetic")
        self.assertEqual(eval_quality.summary_payload(results, [])[0]["repo"], "synthetic")

    def test_evaluate_quality_auto_live_delta_payload(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        capped_rows = [{
            "lane": "auto",
            "predicted_reads": 2,
            "hits": 1,
            "precision": 0.5,
            "recall": 0.25,
            "avg_elapsed_ms": 10.0,
            "logic_additions": 0,
            "logic_hits": 0,
            "live_logic_runs": 0,
            "live_logic_hits": 0,
            "timeouts": 0,
        }]
        uncapped_rows = [{
            **capped_rows[0],
            "predicted_reads": 3,
            "precision": 1 / 3,
            "avg_elapsed_ms": 15.5,
            "logic_predicted_reads": 1,
            "logic_additions": 1,
            "logic_precision": 0.0,
            "live_logic_predicted_reads": 1,
            "live_logic_runs": 1,
            "live_logic_precision": 0.0,
        }]

        delta = eval_quality.auto_live_delta(capped_rows, uncapped_rows)

        self.assertEqual(delta["lane"], "auto")
        self.assertEqual(delta["capped_baseline_source"], "primary_historical")
        self.assertEqual(delta["delta"]["predicted_reads"], 1.0)
        self.assertEqual(delta["delta"]["hits"], 0.0)
        self.assertAlmostEqual(delta["delta"]["precision"], (1 / 3) - 0.5)
        self.assertEqual(delta["delta"]["avg_elapsed_ms"], 5.5)
        self.assertEqual(delta["delta"]["logic_predicted_reads"], 1.0)
        self.assertEqual(delta["delta"]["logic_additions"], 1.0)
        self.assertEqual(delta["delta"]["logic_precision"], 0.0)
        self.assertEqual(delta["delta"]["live_logic_predicted_reads"], 1.0)
        self.assertEqual(delta["delta"]["live_logic_runs"], 1.0)
        self.assertEqual(delta["delta"]["live_logic_precision"], 0.0)

    def test_evaluate_quality_historical_report_explains_auto_cap_skips(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        report = eval_quality.render_predictor([], historical_rows=[{
            "lane": "auto",
            "sessions": 1,
            "predicted_reads": 2,
            "hits": 1,
            "precision": 0.5,
            "recall": 1.0,
            "avg_elapsed_ms": 7.0,
            "logic_additions": 0,
            "logic_hits": 0,
            "live_logic_runs": 0,
            "live_logic_hits": 0,
            "relaxed_budget_runs": 0,
            "avg_effective_timeout_ms": 0.0,
            "auto_live_cap_skips": 1,
            "timeouts": 0,
        }])

        self.assertIn("Auto live cap skips", report)
        self.assertIn("conservative budget telemetry", report)

    def test_evaluate_quality_historical_report_includes_logic_source_quality(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        report = eval_quality.render_predictor([], historical_rows=[{
            "lane": "auto",
            "sessions": 1,
            "predicted_reads": 2,
            "hits": 1,
            "precision": 0.5,
            "recall": 1.0,
            "avg_elapsed_ms": 7.0,
            "logic_predicted_reads": 2,
            "logic_additions": 0,
            "logic_hits": 1,
            "logic_precision": 0.5,
            "live_logic_predicted_reads": 1,
            "live_logic_runs": 1,
            "live_logic_hits": 1,
            "live_logic_precision": 1.0,
            "relaxed_budget_runs": 0,
            "avg_effective_timeout_ms": 0.0,
            "auto_live_cap_skips": 0,
            "timeouts": 0,
        }])

        self.assertIn("### Logic Source Quality", report)
        self.assertIn("Aggregate logic quality: 1/2 (0.5000) logic hits, 1/1 (1.0000) live hits.", report)
        self.assertIn("| auto | 2 | 1 | 0.5000 | 1 | 1 | 1.0000 |", report)

    def test_evaluate_quality_historical_report_includes_scope_note(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        report = eval_quality.render_predictor(
            [],
            historical_rows=[{
                "lane": "auto",
                "sessions": 1,
                "predicted_reads": 2,
                "hits": 1,
                "precision": 0.5,
                "recall": 1.0,
                "avg_elapsed_ms": 7.0,
                "logic_additions": 0,
                "logic_hits": 0,
                "live_logic_runs": 0,
                "live_logic_hits": 0,
                "relaxed_budget_runs": 0,
                "avg_effective_timeout_ms": 0.0,
                "auto_live_cap_skips": 0,
                "timeouts": 0,
            }],
            historical_scope="Filtered to the uncapped `auto` lane.",
        )

        self.assertIn("Filtered to the uncapped `auto` lane.", report)
        self.assertLess(
            report.index("Filtered to the uncapped"),
            report.index("| Lane | Sessions |"),
        )

    def test_evaluate_quality_historical_report_includes_run_config(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        report = eval_quality.render_predictor(
            [],
            historical_rows=[{
                "lane": "auto",
                "sessions": 1,
                "predicted_reads": 2,
                "hits": 1,
                "precision": 0.5,
                "recall": 1.0,
                "avg_elapsed_ms": 7.0,
                "logic_additions": 0,
                "logic_hits": 0,
                "live_logic_runs": 0,
                "live_logic_hits": 0,
                "relaxed_budget_runs": 0,
                "avg_effective_timeout_ms": 0.0,
                "auto_live_cap_skips": 0,
                "timeouts": 0,
            }],
            historical_config={
                "corpus": "data/first_moves_corpus.jsonl",
                "sample_limit": 20,
                "live_limit": 8,
                "auto_live_limit": None,
                "effective_auto_live_limit": 8,
                "logic_overlay": "data/first_moves_logic_overlay.json",
                "logic_timeout_ms": 1500,
                "historical_lanes": ["auto"],
            },
        )

        self.assertIn("Run config:", report)
        self.assertIn("corpus `data/first_moves_corpus.jsonl`", report)
        self.assertIn("auto-live limit `default`", report)
        self.assertIn("effective auto-live `8`", report)
        self.assertIn("lanes `auto`", report)
        self.assertLess(report.index("Run config:"), report.index("| Lane | Sessions |"))

    def test_evaluate_quality_writes_uncapped_auto_live_artifacts(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        capped_row = {
            "lane": "auto",
            "sessions": 1,
            "predicted_reads": 2,
            "hits": 1,
            "precision": 0.5,
            "recall": 1.0,
            "avg_elapsed_ms": 7.0,
            "logic_additions": 0,
            "logic_hits": 0,
            "live_logic_runs": 0,
            "live_logic_hits": 0,
            "relaxed_budget_runs": 0,
            "avg_effective_timeout_ms": 0.0,
            "auto_live_cap_skips": 1,
            "timeouts": 0,
        }
        uncapped_row = {
            **capped_row,
            "predicted_reads": 3,
            "logic_predicted_reads": 1,
            "logic_additions": 1,
            "logic_hits": 0,
            "logic_precision": 0.0,
            "live_logic_predicted_reads": 1,
            "live_logic_runs": 1,
            "live_logic_hits": 0,
            "live_logic_precision": 0.0,
            "auto_live_cap_skips": 0,
        }
        calls = []
        old_collect = eval_quality.collect
        old_historical_sample = eval_quality.historical_sample
        try:
            eval_quality.collect = lambda **_kwargs: []

            def fake_historical_sample(*_args, **kwargs):
                lane_names = kwargs.get("lane_names")
                calls.append((
                    kwargs.get("auto_live_limit"),
                    frozenset(lane_names) if lane_names is not None else None,
                ))
                return [uncapped_row if kwargs.get("auto_live_limit") == -1 else capped_row]

            eval_quality.historical_sample = fake_historical_sample
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                capped_out = root / "capped.md"
                uncapped_out = root / "uncapped.md"
                uncapped_summary = root / "uncapped.json"
                output = StringIO()
                with redirect_stdout(output):
                    rc = eval_quality.main([
                        "--historical-only",
                        "--historical-sample", "1",
                        "--write-docs",
                        "--historical-out", str(capped_out),
                        "--historical-auto-uncapped-out", str(uncapped_out),
                        "--historical-auto-uncapped-summary-out", str(uncapped_summary),
                    ])
                capped_text = capped_out.read_text(encoding="utf-8")
                uncapped_text = uncapped_out.read_text(encoding="utf-8")
                uncapped_payload = json.loads(uncapped_summary.read_text(encoding="utf-8"))
        finally:
            eval_quality.collect = old_collect
            eval_quality.historical_sample = old_historical_sample

        self.assertEqual(rc, 0)
        self.assertEqual(calls, [(None, None), (-1, frozenset({"auto"}))])
        self.assertIn("Auto live cap skips", capped_text)
        self.assertIn("Filtered to the uncapped `auto` lane", uncapped_text)
        self.assertIn("## Auto-Live Cap Delta", uncapped_text)
        self.assertIn("Capped baseline source: `primary_historical`.", uncapped_text)
        self.assertIn("| auto | 1 | 3 | 1 |", uncapped_text)
        self.assertEqual(uncapped_payload["historical_sample"], [uncapped_row])
        self.assertIn("uncapped `auto` lane", uncapped_payload["historical_scope"])
        self.assertEqual(uncapped_payload["historical_lanes"], ["auto"])
        self.assertEqual(uncapped_payload["historical_logic_quality"]["logic_predicted_reads"], 1)
        self.assertEqual(uncapped_payload["historical_config"]["historical_lanes"], ["auto"])
        self.assertEqual(uncapped_payload["historical_config"]["auto_live_limit"], -1)
        self.assertEqual(
            uncapped_payload["historical_config"]["effective_auto_live_limit"],
            -1,
        )
        self.assertEqual(
            uncapped_payload["auto_live_delta"]["capped_baseline_source"],
            "primary_historical",
        )
        self.assertEqual(
            uncapped_payload["auto_live_delta"]["delta"]["predicted_reads"],
            1.0,
        )
        self.assertEqual(
            uncapped_payload["auto_live_delta"]["delta"]["logic_additions"],
            1.0,
        )

    def test_evaluate_quality_uncapped_delta_computes_capped_auto_when_primary_excludes_auto(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        live_row = {
            "lane": "live_bounded",
            "sessions": 1,
            "predicted_reads": 2,
            "hits": 1,
            "precision": 0.5,
            "recall": 1.0,
            "avg_elapsed_ms": 7.0,
            "logic_predicted_reads": 0,
            "logic_additions": 0,
            "logic_hits": 0,
            "logic_precision": 0.0,
            "live_logic_predicted_reads": 0,
            "live_logic_runs": 1,
            "live_logic_hits": 0,
            "live_logic_precision": 0.0,
            "relaxed_budget_runs": 0,
            "avg_effective_timeout_ms": 0.0,
            "auto_live_cap_skips": 0,
            "timeouts": 0,
        }
        capped_auto = {
            **live_row,
            "lane": "auto",
            "logic_predicted_reads": 0,
            "live_logic_runs": 0,
            "live_logic_predicted_reads": 0,
            "auto_live_cap_skips": 1,
        }
        uncapped_auto = {
            **capped_auto,
            "predicted_reads": 3,
            "logic_predicted_reads": 1,
            "logic_additions": 1,
            "logic_hits": 0,
            "logic_precision": 0.0,
            "live_logic_predicted_reads": 1,
            "live_logic_runs": 1,
            "live_logic_hits": 0,
            "live_logic_precision": 0.0,
            "auto_live_cap_skips": 0,
        }
        calls = []
        old_collect = eval_quality.collect
        old_historical_sample = eval_quality.historical_sample
        try:
            eval_quality.collect = lambda **_kwargs: []

            def fake_historical_sample(*_args, **kwargs):
                lane_names = kwargs.get("lane_names")
                call = (
                    kwargs.get("auto_live_limit"),
                    frozenset(lane_names) if lane_names is not None else None,
                )
                calls.append(call)
                if lane_names == {"live_bounded"}:
                    return [live_row]
                if kwargs.get("auto_live_limit") == -1:
                    return [uncapped_auto]
                return [capped_auto]

            eval_quality.historical_sample = fake_historical_sample
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                uncapped_out = root / "uncapped.md"
                uncapped_summary = root / "uncapped.json"
                output = StringIO()
                with redirect_stdout(output):
                    rc = eval_quality.main([
                        "--historical-only",
                        "--historical-sample", "1",
                        "--historical-lanes", "live_bounded",
                        "--historical-auto-uncapped-out", str(uncapped_out),
                        "--historical-auto-uncapped-summary-out", str(uncapped_summary),
                    ])
                uncapped_text = uncapped_out.read_text(encoding="utf-8")
                uncapped_payload = json.loads(uncapped_summary.read_text(encoding="utf-8"))
        finally:
            eval_quality.collect = old_collect
            eval_quality.historical_sample = old_historical_sample

        self.assertEqual(rc, 0)
        self.assertEqual(
            calls,
            [
                (None, frozenset({"live_bounded"})),
                (None, frozenset({"auto"})),
                (-1, frozenset({"auto"})),
            ],
        )
        self.assertIn("computed separately", uncapped_text)
        self.assertIn("Capped baseline source: `separate_auto_replay`.", uncapped_text)
        self.assertIn("computed separately", uncapped_payload["historical_scope"])
        self.assertEqual(uncapped_payload["historical_lanes"], ["auto"])
        self.assertEqual(uncapped_payload["historical_logic_quality"]["logic_predicted_reads"], 1)
        self.assertEqual(uncapped_payload["historical_config"]["auto_live_limit"], -1)
        self.assertEqual(
            uncapped_payload["auto_live_delta"]["capped_baseline_source"],
            "separate_auto_replay",
        )
        self.assertEqual(
            uncapped_payload["auto_live_delta"]["delta"]["predicted_reads"],
            1.0,
        )

    def test_evaluate_quality_uncapped_auto_live_requires_historical_sample(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit) as ctx:
                eval_quality.main([
                    "--historical-auto-uncapped-out",
                    str(Path(tmp) / "uncapped.md"),
                ])

        self.assertEqual(ctx.exception.code, 2)

    def test_evaluate_quality_historical_sample_can_filter_lanes(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            target = root / "logic.py"
            target.write_text("x", encoding="utf-8")
            corpus = Path(tmp) / "corpus.jsonl"
            corpus.write_text(
                json.dumps({
                    "project_root": str(root),
                    "first_user_text": "study prolog logic reasoner",
                    "tool_calls": [
                        {"name": "Read", "input": {"file_path": str(target)}},
                    ],
                }) + "\n",
                encoding="utf-8",
            )

            calls = Counter()

            def fake_predict(_root, _prompt, **kwargs):
                logic_mode = kwargs.get("logic_mode")
                calls[logic_mode] += 1
                return move_predictor.PredictionBundle(
                    intent="explore",
                    moves=[
                        move_predictor.Move(
                            kind="read",
                            payload={"file_path": str(target)},
                            confidence=0.9,
                            reason="synthetic",
                        ),
                    ],
                    notes=[],
                )

            old_predict = eval_quality.move_predictor.predict
            try:
                eval_quality.move_predictor.predict = fake_predict
                rows = eval_quality.historical_sample(
                    corpus,
                    limit=1,
                    live_limit=1,
                    logic_overlay_path=None,
                    logic_timeout_ms=1500,
                    auto_live_limit=-1,
                    lane_names={"auto"},
                )
            finally:
                eval_quality.move_predictor.predict = old_predict

        self.assertEqual([row["lane"] for row in rows], ["auto"])
        self.assertEqual(calls, Counter({"auto": 1}))

    def test_evaluate_quality_historical_lanes_cli_filters_primary_sample(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        row = {
            "lane": "auto",
            "sessions": 1,
            "predicted_reads": 2,
            "hits": 1,
            "precision": 0.5,
            "recall": 1.0,
            "avg_elapsed_ms": 7.0,
            "logic_additions": 0,
            "logic_hits": 0,
            "live_logic_runs": 0,
            "live_logic_hits": 0,
            "relaxed_budget_runs": 0,
            "avg_effective_timeout_ms": 0.0,
            "auto_live_cap_skips": 0,
            "timeouts": 0,
        }
        calls = []
        old_collect = eval_quality.collect
        old_historical_sample = eval_quality.historical_sample
        try:
            eval_quality.collect = lambda **_kwargs: []

            def fake_historical_sample(*_args, **kwargs):
                calls.append(kwargs.get("lane_names"))
                return [row]

            eval_quality.historical_sample = fake_historical_sample
            output = StringIO()
            with redirect_stdout(output):
                rc = eval_quality.main([
                    "--historical-only",
                    "--historical-sample", "1",
                    "--historical-lanes", "auto,live_bounded",
                ])
        finally:
            eval_quality.collect = old_collect
            eval_quality.historical_sample = old_historical_sample

        self.assertEqual(rc, 0)
        self.assertEqual(calls, [{"auto", "live_bounded"}])
        self.assertIn("| auto |", output.getvalue())
        self.assertIn("Filtered to historical lane(s): `live_bounded`, `auto`.", output.getvalue())

    def test_evaluate_quality_historical_lanes_scope_written_in_full_docs_run(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        row = {
            "lane": "auto",
            "sessions": 1,
            "predicted_reads": 2,
            "hits": 1,
            "precision": 0.5,
            "recall": 1.0,
            "avg_elapsed_ms": 7.0,
            "logic_additions": 0,
            "logic_hits": 0,
            "live_logic_runs": 0,
            "live_logic_hits": 0,
            "relaxed_budget_runs": 0,
            "avg_effective_timeout_ms": 0.0,
            "auto_live_cap_skips": 0,
            "timeouts": 0,
        }
        old_collect = eval_quality.collect
        old_historical_sample = eval_quality.historical_sample
        try:
            eval_quality.collect = lambda **_kwargs: []
            eval_quality.historical_sample = lambda *_args, **_kwargs: [row]
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                direct_out = root / "direct.md"
                predictor_out = root / "predictor.md"
                historical_out = root / "historical.md"
                output = StringIO()
                with redirect_stdout(output):
                    rc = eval_quality.main([
                        "--write-docs",
                        "--historical-sample", "1",
                        "--historical-lanes", "auto",
                        "--direct-out", str(direct_out),
                        "--predictor-out", str(predictor_out),
                        "--historical-out", str(historical_out),
                    ])
                historical_text = historical_out.read_text(encoding="utf-8")
        finally:
            eval_quality.collect = old_collect
            eval_quality.historical_sample = old_historical_sample

        self.assertEqual(rc, 0)
        self.assertIn("Filtered to historical lane(s): `auto`.", historical_text)

    def test_evaluate_quality_historical_lanes_cli_rejects_unknown_lane(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        with self.assertRaises(SystemExit) as ctx:
            eval_quality.main([
                "--historical-only",
                "--historical-sample", "1",
                "--historical-lanes", "auto,missing",
            ])

        self.assertEqual(ctx.exception.code, 2)

    def test_evaluate_quality_historical_lanes_all_must_stand_alone(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        self.assertIsNone(eval_quality.parse_historical_lanes("all"))
        with self.assertRaises(ValueError):
            eval_quality.parse_historical_lanes("all,auto")
        with self.assertRaises(SystemExit) as ctx:
            eval_quality.main([
                "--historical-only",
                "--historical-sample", "1",
                "--historical-lanes", "all,auto",
            ])

        self.assertEqual(ctx.exception.code, 2)

    def test_evaluate_quality_historical_live_limit_is_per_lane(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            target = root / "logic.py"
            target.write_text("x", encoding="utf-8")
            corpus = Path(tmp) / "corpus.jsonl"
            rows = [
                {
                    "project_root": str(root),
                    "first_user_text": f"study logic case {i}",
                    "tool_calls": [
                        {"name": "Read", "input": {"file_path": str(target)}},
                    ],
                }
                for i in range(3)
            ]
            corpus.write_text(
                "".join(json.dumps(row) + "\n" for row in rows),
                encoding="utf-8",
            )

            calls = Counter()

            def fake_predict(_root, _prompt, **kwargs):
                logic_mode = kwargs.get("logic_mode")
                timeout_ms = kwargs.get("logic_timeout_ms", 1500)
                calls[logic_mode] += 1
                notes = []
                live_used = logic_mode in {"live_bounded", "auto"} and timeout_ms >= 1000
                if live_used:
                    notes = [
                        f"logic {logic_mode}: 1 candidate(s)",
                        f"logic {logic_mode}: live used (swi=ok, problog=skipped_budget)",
                    ]
                return move_predictor.PredictionBundle(
                    intent="explore",
                    moves=[
                        move_predictor.Move(
                            kind="read",
                            payload={
                                "file_path": str(target),
                                **({"source_layer": "live_swi"} if live_used else {}),
                            },
                            confidence=0.9,
                            reason="synthetic",
                        ),
                    ],
                    notes=notes,
                )

            old_predict = eval_quality.move_predictor.predict
            try:
                eval_quality.move_predictor.predict = fake_predict
                sample = eval_quality.historical_sample(
                    corpus,
                    limit=3,
                    live_limit=2,
                    logic_overlay_path=None,
                    logic_timeout_ms=1500,
                )
            finally:
                eval_quality.move_predictor.predict = old_predict

        by_lane = {row["lane"]: row for row in sample}
        self.assertEqual(by_lane["baseline"]["sessions"], 3)
        self.assertEqual(by_lane["topic_prefer"]["sessions"], 3)
        self.assertEqual(by_lane["cached_overlay"]["sessions"], 3)
        self.assertEqual(by_lane["live_bounded"]["sessions"], 2)
        self.assertEqual(by_lane["auto"]["sessions"], 3)
        self.assertEqual(calls["live_bounded"], 2)
        self.assertEqual(calls["auto"], 3)
        self.assertEqual(by_lane["live_bounded"]["logic_additions"], 2)
        self.assertEqual(by_lane["live_bounded"]["logic_predicted_reads"], 2)
        self.assertEqual(by_lane["live_bounded"]["logic_hits"], 2)
        self.assertEqual(by_lane["live_bounded"]["logic_precision"], 1.0)
        self.assertEqual(by_lane["live_bounded"]["live_logic_predicted_reads"], 2)
        self.assertEqual(by_lane["live_bounded"]["live_logic_runs"], 2)
        self.assertEqual(by_lane["live_bounded"]["live_logic_hits"], 2)
        self.assertEqual(by_lane["live_bounded"]["live_logic_precision"], 1.0)
        self.assertEqual(by_lane["auto"]["logic_additions"], 2)
        self.assertEqual(by_lane["auto"]["logic_predicted_reads"], 2)
        self.assertEqual(by_lane["auto"]["logic_hits"], 2)
        self.assertEqual(by_lane["auto"]["logic_precision"], 1.0)
        self.assertEqual(by_lane["auto"]["live_logic_predicted_reads"], 2)
        self.assertEqual(by_lane["auto"]["live_logic_runs"], 2)
        self.assertEqual(by_lane["auto"]["live_logic_hits"], 2)
        self.assertEqual(by_lane["auto"]["live_logic_precision"], 1.0)
        self.assertEqual(by_lane["auto"]["relaxed_budget_runs"], 0)
        self.assertEqual(by_lane["auto"]["avg_effective_timeout_ms"], 0.0)
        self.assertEqual(by_lane["auto"]["auto_live_cap_skips"], 1)

    def test_evaluate_quality_negative_auto_live_limit_disables_cap(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            target = root / "logic.py"
            target.write_text("x", encoding="utf-8")
            corpus = Path(tmp) / "corpus.jsonl"
            rows = [
                {
                    "project_root": str(root),
                    "first_user_text": f"study prolog logic reasoner case {i}",
                    "tool_calls": [
                        {"name": "Read", "input": {"file_path": str(target)}},
                    ],
                }
                for i in range(3)
            ]
            corpus.write_text(
                "".join(json.dumps(row) + "\n" for row in rows),
                encoding="utf-8",
            )

            def fake_predict(_root, _prompt, **kwargs):
                logic_mode = kwargs.get("logic_mode")
                timeout_ms = kwargs.get("logic_timeout_ms", 1500)
                live_used = logic_mode in {"live_bounded", "auto"} and timeout_ms >= 1000
                notes = []
                if live_used:
                    notes = [
                        f"logic {logic_mode}: 1 candidate(s)",
                        f"logic {logic_mode}: live used (swi=ok, problog=skipped_budget)",
                    ]
                return move_predictor.PredictionBundle(
                    intent="explore",
                    moves=[
                        move_predictor.Move(
                            kind="read",
                            payload={
                                "file_path": str(target),
                                **({"source_layer": "live_swi"} if live_used else {}),
                            },
                            confidence=0.9,
                            reason="synthetic",
                        ),
                    ],
                    notes=notes,
                )

            old_predict = eval_quality.move_predictor.predict
            try:
                eval_quality.move_predictor.predict = fake_predict
                sample = eval_quality.historical_sample(
                    corpus,
                    limit=3,
                    live_limit=2,
                    logic_overlay_path=None,
                    logic_timeout_ms=1500,
                    auto_live_limit=-1,
                )
            finally:
                eval_quality.move_predictor.predict = old_predict

        by_lane = {row["lane"]: row for row in sample}
        self.assertEqual(by_lane["live_bounded"]["sessions"], 2)
        self.assertEqual(by_lane["auto"]["sessions"], 3)
        self.assertEqual(by_lane["auto"]["logic_additions"], 3)
        self.assertEqual(by_lane["auto"]["live_logic_runs"], 3)
        self.assertEqual(by_lane["auto"]["auto_live_cap_skips"], 0)

    def test_evaluate_quality_timeout_counter_ignores_effective_timeout_note(self):
        sys.path.insert(0, str(_SCRIPTS))
        import evaluate_first_moves_quality as eval_quality  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            target = root / "logic.py"
            target.write_text("x", encoding="utf-8")
            corpus = Path(tmp) / "corpus.jsonl"
            corpus.write_text(
                json.dumps({
                    "project_root": str(root),
                    "first_user_text": "study problog probability reasoner",
                    "tool_calls": [
                        {"name": "Read", "input": {"file_path": str(target)}},
                    ],
                }) + "\n",
                encoding="utf-8",
            )

            def fake_predict(_root, _prompt, **kwargs):
                logic_mode = kwargs.get("logic_mode")
                notes = []
                if logic_mode == "auto":
                    notes = [
                        "logic auto: 1 candidate(s)",
                        "logic auto: live used (swi=ok, problog=ok, effective_timeout_ms=2500)",
                    ]
                elif logic_mode == "live_bounded":
                    notes = [
                        "logic live_bounded: live used (swi=timeout, problog=skipped_budget)",
                    ]
                return move_predictor.PredictionBundle(
                    intent="explore",
                    moves=[
                        move_predictor.Move(
                            kind="read",
                            payload={
                                "file_path": str(target),
                                **({"source_layer": "live_problog"} if logic_mode == "auto" else {}),
                            },
                            confidence=0.9,
                            reason="synthetic",
                        ),
                    ],
                    notes=notes,
                )

            old_predict = eval_quality.move_predictor.predict
            try:
                eval_quality.move_predictor.predict = fake_predict
                sample = eval_quality.historical_sample(
                    corpus,
                    limit=1,
                    live_limit=1,
                    logic_overlay_path=None,
                    logic_timeout_ms=1500,
                )
            finally:
                eval_quality.move_predictor.predict = old_predict

        by_lane = {row["lane"]: row for row in sample}
        self.assertEqual(by_lane["auto"]["timeouts"], 0)
        self.assertEqual(by_lane["auto"]["live_logic_runs"], 1)
        self.assertEqual(by_lane["auto"]["relaxed_budget_runs"], 1)
        self.assertEqual(by_lane["auto"]["avg_effective_timeout_ms"], 2500.0)
        self.assertEqual(by_lane["auto"]["effective_timeout_ms_max"], 2500)
        self.assertEqual(by_lane["live_bounded"]["timeouts"], 1)

    def test_predict_routes_prompt_named_source_filenames_before_generic_subsystem_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            team = root / "src" / "team_app"
            team.mkdir(parents=True)
            for name in (
                "CLAUDE.md",
                "AGENTS.md",
                "README.md",
                "CMakeLists.txt",
            ):
                (root / name).write_text("x", encoding="utf-8")
            for name in (
                "team_workflow_controller.h",
                "console_shell.h",
                "agent_process.h",
                "team_app_pch.h",
            ):
                (team / name).write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "study the team_app architecture: team workflow controller, "
                "agent process, and console shell threading",
                index_path=root / "missing-index.json",
            )

            paths = [
                Path(m.payload.get("file_path", "")).name
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertIn("team_workflow_controller.h", paths)
            self.assertIn("console_shell.h", paths)
            self.assertIn("agent_process.h", paths)
            if "team_app_pch.h" in paths:
                pch_index = paths.index("team_app_pch.h")
                self.assertLess(paths.index("team_workflow_controller.h"), pch_index)
                self.assertLess(paths.index("console_shell.h"), pch_index)
                self.assertLess(paths.index("agent_process.h"), pch_index)

    def test_predict_routes_singular_prompt_to_plural_subsystem_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plugin_dir = root / "plugins"
            hookify = plugin_dir / "hookify"
            hooks = hookify / "hooks"
            hookify.mkdir(parents=True)
            hooks.mkdir(parents=True)
            readme = hookify / "README.md"
            hook = hooks / "hook_handler.py"
            readme.write_text("x", encoding="utf-8")
            hook.write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "study the plugin architecture and hook surfaces",
                index_path=root / "missing-index.json",
            )

            paths = [
                Path(m.payload.get("file_path", "")).as_posix()
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertTrue(any(path.endswith("plugins/hookify/README.md") for path in paths))
            self.assertTrue(any(path.endswith("plugins/hookify/hooks/hook_handler.py") for path in paths))

    def test_predict_routes_plugin_ecosystem_hooks_commands_and_examples(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plugins = root / "plugins"
            security = plugins / "security-guidance" / "hooks"
            commands = plugins / "commit-commands" / "commands"
            hooks_example = root / "examples" / "hooks"
            settings = root / "examples" / "settings"
            security.mkdir(parents=True)
            commands.mkdir(parents=True)
            hooks_example.mkdir(parents=True)
            settings.mkdir(parents=True)

            (plugins / "README.md").write_text("x", encoding="utf-8")
            (security / "hooks.json").write_text("x", encoding="utf-8")
            (security / "security_reminder_hook.py").write_text("x", encoding="utf-8")
            (commands / "commit.md").write_text("x", encoding="utf-8")
            (hooks_example / "bash_command_validator_example.py").write_text("x", encoding="utf-8")
            (settings / "README.md").write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "study the plugin architecture, hooks, commands, and skills",
                index_path=root / "missing-index.json",
            )

            paths = [
                Path(m.payload.get("file_path", "")).as_posix()
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertTrue(any(path.endswith("plugins/README.md") for path in paths))
            self.assertTrue(any(path.endswith("plugins/security-guidance/hooks/hooks.json") for path in paths))
            self.assertTrue(any(path.endswith("plugins/security-guidance/hooks/security_reminder_hook.py") for path in paths))
            self.assertTrue(any(path.endswith("plugins/commit-commands/commands/commit.md") for path in paths))
            self.assertTrue(any(path.endswith("examples/hooks/bash_command_validator_example.py") for path in paths))
            self.assertTrue(any(path.endswith("examples/settings/README.md") for path in paths))

    def test_predict_routes_cookbook_topical_directories_before_generic_subtrees(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            managed = root / "managed_agents"
            patterns = root / "patterns" / "agents"
            skills = root / "skills"
            tool_use = root / "tool_use"
            managed.mkdir(parents=True)
            patterns.mkdir(parents=True)
            skills.mkdir(parents=True)
            tool_use.mkdir(parents=True)

            (root / "CLAUDE.md").write_text("x", encoding="utf-8")
            (root / "README.md").write_text("x", encoding="utf-8")
            (root / "pyproject.toml").write_text("x", encoding="utf-8")
            (managed / "README.md").write_text("x", encoding="utf-8")
            (managed / "utilities.py").write_text("x", encoding="utf-8")
            (patterns / "README.md").write_text("x", encoding="utf-8")
            (patterns / "util.py").write_text("x", encoding="utf-8")
            (skills / "skill_utils.py").write_text("x", encoding="utf-8")
            (tool_use / "__init__.py").write_text("x", encoding="utf-8")
            (tool_use / "memory_tool.py").write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "Study this repo and identify the cookbook architecture, "
                "managed-agent, skill, pattern, and tool-use surfaces.",
                index_path=root / "missing-index.json",
            )

            paths = [
                Path(m.payload.get("file_path", "")).as_posix()
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertTrue(any(path.endswith("managed_agents/README.md") for path in paths))
            self.assertTrue(any(path.endswith("managed_agents/utilities.py") for path in paths))
            self.assertTrue(any(path.endswith("patterns/agents/README.md") for path in paths))
            self.assertTrue(any(path.endswith("patterns/agents/util.py") for path in paths))

    def test_predict_phrase_path_match_beats_loose_token_overlap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            for name in ("CLAUDE.md", "README.md"):
                (root / name).write_text("x", encoding="utf-8")
            (src / "token_usage_reducer.py").write_text("x", encoding="utf-8")
            (src / "token_counter_usage.py").write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "study token usage reduction in this project",
                index_path=root / "missing-index.json",
            )

            source_paths = [
                Path(m.payload.get("file_path", "")).name
                for m in bundle.moves
                if m.kind == "read" and "token" in Path(m.payload.get("file_path", "")).name
            ]
            self.assertGreaterEqual(len(source_paths), 2)
            self.assertEqual(source_paths[0], "token_usage_reducer.py")

    def test_predict_routes_frontend_source_extensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            components = root / "src" / "components"
            components.mkdir(parents=True)
            for name in ("CLAUDE.md", "README.md"):
                (root / name).write_text("x", encoding="utf-8")
            expected = {
                "dashboard_renderer.tsx",
                "dashboard_store.js",
                "dashboard_widget.jsx",
                "dashboard_worker.mjs",
            }
            for name in expected:
                (components / name).write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "study dashboard renderer store widget worker frontend flow",
                index_path=root / "missing-index.json",
            )

            source_paths = {
                Path(m.payload.get("file_path", "")).name
                for m in bundle.moves
                if m.kind == "read"
            }
            self.assertTrue(expected <= source_paths)

    def test_iter_source_files_includes_common_non_python_extensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            (root / "README.md").write_text("project", encoding="utf-8")
            expected = {
                "service.cc",
                "engine.cxx",
                "public.hh",
                "screen.tsx",
                "widget.jsx",
                "bridge.mjs",
                "Controller.java",
                "Worker.kt",
                "Program.cs",
            }
            for name in expected:
                (src / name).write_text("x", encoding="utf-8")

            files = list(move_predictor._iter_source_files(
                str(root),
                max_files=50,
                include_tests=True,
            ))

        self.assertTrue(expected <= {path.name for path in files})

    def test_git_source_pathspecs_stay_aligned_with_source_extensions(self):
        sys.path.insert(0, str(_SCRIPTS))
        import build_first_moves_logic_overlay as logic_builder  # type: ignore

        old_scan_cache = move_predictor._GIT_SOURCE_SCAN_PATHSPECS_CACHE
        old_fingerprint_cache = move_predictor._GIT_FINGERPRINT_PATHSPECS_CACHE
        old_db_fingerprint_cache = first_moves_db._GIT_FINGERPRINT_PATHSPECS_CACHE
        try:
            move_predictor._GIT_SOURCE_SCAN_PATHSPECS_CACHE = None
            move_predictor._GIT_FINGERPRINT_PATHSPECS_CACHE = None
            first_moves_db._GIT_FINGERPRINT_PATHSPECS_CACHE = None

            source_specs = move_predictor._git_source_scan_pathspecs()
            fingerprint_specs = move_predictor._git_fingerprint_pathspecs()
            db_fingerprint_specs = first_moves_db._git_fingerprint_pathspecs()
        finally:
            move_predictor._GIT_SOURCE_SCAN_PATHSPECS_CACHE = old_scan_cache
            move_predictor._GIT_FINGERPRINT_PATHSPECS_CACHE = old_fingerprint_cache
            first_moves_db._GIT_FINGERPRINT_PATHSPECS_CACHE = old_db_fingerprint_cache

        expected_specs = {f"*{ext}" for ext in move_predictor.SOURCE_EXTENSIONS}
        self.assertEqual(set(source_specs), expected_specs)
        self.assertEqual(len(source_specs), len(expected_specs))
        self.assertTrue(expected_specs <= set(fingerprint_specs))
        self.assertTrue(set(move_predictor.SOURCE_EXTENSIONS) <= first_moves_db._FINGERPRINT_SOURCE_SUFFIXES)
        self.assertTrue(expected_specs <= set(db_fingerprint_specs))
        self.assertIn("c_core", move_predictor._SCAN_ROOTS)
        self.assertIn("c_core", move_predictor._SUBSYS_PARENTS)
        self.assertIn("c_core", first_moves_db._FINGERPRINT_SCAN_ROOTS)
        self.assertIn("c_core", logic_builder.SCAN_ROOTS)
        self.assertIn("c_core", fingerprint_specs)
        self.assertIn("c_core", db_fingerprint_specs)

    def test_iter_source_files_git_pathspec_keeps_top_level_and_nested_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def git(*args):
                try:
                    proc = subprocess.run(
                        ["git", *args],
                        cwd=root,
                        capture_output=True,
                        text=True,
                        timeout=15,
                        check=False,
                    )
                except FileNotFoundError:
                    self.skipTest("git is not available")
                if proc.returncode != 0:
                    self.fail(f"git {' '.join(args)} failed: {proc.stderr}")
                return proc

            git("init")
            src = root / "src"
            nested = src / "features"
            c_core = root / "c_core" / "src"
            vendor = root / "vendor"
            nested.mkdir(parents=True)
            c_core.mkdir(parents=True)
            vendor.mkdir()
            (root / "README.md").write_text("project", encoding="utf-8")
            top = root / "top_level_tool.py"
            feature = nested / "FeaturePanel.tsx"
            c_core_facade = c_core / "runtime_facade.cpp"
            ignored = vendor / "FeaturePanel.tsx"
            noise = src / "notes.txt"
            declaration = nested / "FeaturePanel.d.ts"
            minified = nested / "FeaturePanel.min.js"
            generated = nested / "FeaturePanel.generated.ts"
            top.write_text("x", encoding="utf-8")
            feature.write_text("x", encoding="utf-8")
            c_core_facade.write_text("x", encoding="utf-8")
            ignored.write_text("x", encoding="utf-8")
            noise.write_text("x", encoding="utf-8")
            declaration.write_text("x", encoding="utf-8")
            minified.write_text("x", encoding="utf-8")
            generated.write_text("x", encoding="utf-8")
            git("add", ".")
            git(
                "-c", "user.email=first-moves@example.invalid",
                "-c", "user.name=First Moves Test",
                "commit", "-m", "init",
            )
            untracked = nested / "untracked_worker.mjs"
            untracked.write_text("x", encoding="utf-8")

            files = list(move_predictor._iter_source_files(
                str(root),
                max_files=50,
                include_tests=True,
            ))

        names = {path.name for path in files}
        rels = {
            path.resolve().relative_to(root.resolve()).as_posix()
            for path in files
        }
        self.assertIn(top.name, names)
        self.assertIn(feature.name, names)
        self.assertIn(untracked.name, names)
        self.assertIn(c_core_facade.resolve().relative_to(root.resolve()).as_posix(), rels)
        self.assertNotIn(ignored.resolve().relative_to(root.resolve()).as_posix(), rels)
        self.assertNotIn(noise.name, names)
        self.assertNotIn(declaration.name, names)
        self.assertNotIn(minified.name, names)
        self.assertNotIn(generated.name, names)

    def test_predict_rare_prompt_token_beats_generic_tool_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            for name in ("CLAUDE.md", "README.md"):
                (root / name).write_text("x", encoding="utf-8")
            (src / "first_steps_predictor.py").write_text("x", encoding="utf-8")
            (src / "generic_tool.py").write_text("x", encoding="utf-8")
            (src / "build_tool.py").write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "study the first-steps tool",
                index_path=root / "missing-index.json",
            )

            source_paths = [
                Path(m.payload.get("file_path", "")).name
                for m in bundle.moves
                if m.kind == "read" and Path(m.payload.get("file_path", "")).suffix == ".py"
            ]
            self.assertTrue(source_paths)
            self.assertEqual(source_paths[0], "first_steps_predictor.py")

    def test_predict_related_first_moves_neighbors_are_promoted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mcp = root / "src" / "mcp"
            hooks = mcp / "hooks"
            tests = root / "tests"
            hooks.mkdir(parents=True)
            tests.mkdir()
            for name in ("CLAUDE.md", "AGENTS.md", "README.md", "CMakeLists.txt"):
                (root / name).write_text("x", encoding="utf-8")
            (mcp / "move_predictor.py").write_text("x", encoding="utf-8")
            (mcp / "codex_preflight.py").write_text("x", encoding="utf-8")
            (hooks / "first_moves_hook.py").write_text("x", encoding="utf-8")
            (hooks / "first_moves_hit_tracker_hook.py").write_text("x", encoding="utf-8")
            (tests / "test_first_moves.py").write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "study first_moves hooks and Codex preflight tests",
                index_path=root / "missing-index.json",
            )

            paths = [
                Path(m.payload.get("file_path", "")).name
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertIn("move_predictor.py", paths)
            self.assertIn("first_moves_hook.py", paths)
            self.assertIn("codex_preflight.py", paths)
            self.assertIn("test_first_moves.py", paths)

    def test_predict_first_moves_tool_name_routes_to_predictor_stack(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mcp = root / "src" / "mcp"
            hooks = mcp / "hooks"
            scripts = root / "scripts"
            tests = root / "tests"
            hooks.mkdir(parents=True)
            scripts.mkdir()
            tests.mkdir()
            for name in ("CLAUDE.md", "AGENTS.md", "README.md"):
                (root / name).write_text("x", encoding="utf-8")
            for rel in (
                mcp / "move_predictor.py",
                mcp / "first_moves_db.py",
                hooks / "first_moves_hook.py",
                hooks / "first_moves_hit_tracker_hook.py",
                mcp / "codex_preflight.py",
                mcp / "wizard_mcp_server.py",
                scripts / "ab_test_first_moves.py",
                tests / "test_first_moves.py",
            ):
                rel.write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "explain wizard-codex.first_moves_predict hooks, cache "
                "freshness, Codex preflight, and tests",
                index_path=root / "missing-index.json",
            )

            paths = [
                Path(m.payload.get("file_path", "")).name
                for m in bundle.moves
                if m.kind == "read"
            ]
            for expected in (
                "move_predictor.py",
                "first_moves_db.py",
                "first_moves_hook.py",
                "first_moves_hit_tracker_hook.py",
                "codex_preflight.py",
                "wizard_mcp_server.py",
                "ab_test_first_moves.py",
                "test_first_moves.py",
            ):
                self.assertIn(expected, paths)

    def test_predict_first_moves_core_survives_crowded_cache_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mcp = root / "src" / "mcp"
            hooks = mcp / "hooks"
            scripts = root / "scripts"
            tests = root / "tests"
            index_dir = root / "src" / "index"
            hooks.mkdir(parents=True)
            scripts.mkdir()
            tests.mkdir()
            index_dir.mkdir(parents=True)
            for name in (
                "CLAUDE.md", "AGENTS.md", "README.md", "pyproject.toml",
                "package.json", "CMakeLists.txt",
            ):
                (root / name).write_text("x", encoding="utf-8")
            for rel in (
                mcp / "move_predictor.py",
                mcp / "first_moves_db.py",
                mcp / "codex_preflight.py",
                mcp / "session_start_hook.py",
                mcp / "wizard_mcp_server.py",
                hooks / "first_moves_hook.py",
                hooks / "first_moves_hit_tracker_hook.py",
                scripts / "ab_test_first_moves.py",
                scripts / "build_first_moves_logic_overlay.py",
                scripts / "evaluate_first_moves_quality.py",
                tests / "test_first_moves.py",
                index_dir / "knowledge_base.h",
            ):
                rel.write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "improve first_moves cache freshness and Prolog logic overlay",
                index_path=root / "missing-index.json",
            )

            read_moves = [m for m in bundle.moves if m.kind == "read"]
            paths = [Path(m.payload.get("file_path", "")).name for m in read_moves]
            self.assertIn("move_predictor.py", paths)
            predictor = next(
                m for m in read_moves
                if Path(m.payload.get("file_path", "")).name == "move_predictor.py"
            )
            self.assertEqual(predictor.reason, "current first_moves predictor core")
            self.assertGreaterEqual(predictor.confidence, 0.93)
            self.assertIn("session_start_hook.py", paths)
            self.assertIn("build_first_moves_logic_overlay.py", paths)
            self.assertNotIn("knowledge_base.h", paths)

    def test_predict_suppresses_noisy_generated_and_vendor_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            vendor = root / "vendor"
            generated = src / "generated"
            coverage = root / "coverage"
            target = root / "target"
            src.mkdir()
            vendor.mkdir()
            generated.mkdir()
            coverage.mkdir()
            target.mkdir()
            for name in ("CLAUDE.md", "README.md"):
                (root / name).write_text("x", encoding="utf-8")
            (src / "first_moves_hook.py").write_text("x", encoding="utf-8")
            (src / "dashboard_renderer.tsx").write_text("x", encoding="utf-8")
            (src / "dashboard_renderer.d.ts").write_text("x", encoding="utf-8")
            (src / "dashboard_renderer.min.js").write_text("x", encoding="utf-8")
            (src / "dashboard_renderer.generated.ts").write_text("x", encoding="utf-8")
            (src / "first_moves_pb2.py").write_text("x", encoding="utf-8")
            (vendor / "first_moves_hook.py").write_text("x", encoding="utf-8")
            (generated / "dashboard_renderer.tsx").write_text("x", encoding="utf-8")
            (coverage / "dashboard_renderer.tsx").write_text("x", encoding="utf-8")
            (target / "dashboard_renderer.tsx").write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "study first_moves hook implementation and dashboard renderer",
                index_path=root / "missing-index.json",
            )

            paths = [
                Path(m.payload.get("file_path", "")).as_posix()
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertTrue(any(path.endswith("src/first_moves_hook.py") for path in paths))
            self.assertTrue(any(path.endswith("src/dashboard_renderer.tsx") for path in paths))
            self.assertFalse(any("vendor" in path for path in paths))
            self.assertFalse(any("generated" in path for path in paths))
            self.assertFalse(any("coverage" in path for path in paths))
            self.assertFalse(any("target" in path for path in paths))
            self.assertFalse(any(path.endswith("dashboard_renderer.d.ts") for path in paths))
            self.assertFalse(any(path.endswith("dashboard_renderer.min.js") for path in paths))
            self.assertFalse(any(path.endswith("dashboard_renderer.generated.ts") for path in paths))
            self.assertFalse(any(path.endswith("first_moves_pb2.py") for path in paths))

    def test_predict_real_supervision_prompt_routes_without_duplicate_baselines(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            team = root / "src" / "team_app"
            team.mkdir(parents=True)
            for name in ("CLAUDE.md", "AGENTS.md", "README.md", "CMakeLists.txt"):
                (root / name).write_text("x", encoding="utf-8")
            (team / "app_window.cpp").write_text("x", encoding="utf-8")
            (team / "team_workflow_controller.h").write_text("x", encoding="utf-8")

            first_moves_db.record_prefetch(
                project_root=tmp,
                session_id="s-real",
                prompt_sha256="real",
                intent="explore",
                paths=[str(root / "claude.md"), str(root / "readme.md")],
                confidence=0.9,
            )
            prompt = _real_supervision_prompt(root)
            bundle = move_predictor.predict(tmp, prompt, index_path=root / "missing-index.json")

            read_paths = [
                Path(m.payload.get("file_path", "")).name.lower()
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertEqual(read_paths.count("claude.md"), 1)
            self.assertEqual(read_paths.count("readme.md"), 1)
            self.assertTrue(any(name in read_paths for name in (
                "app_window.cpp",
                "team_workflow_controller.h",
            )))

    def test_predict_mempalace_architecture_ignores_low_signal_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "mempalace"
            pkg.mkdir()
            for name in ("CLAUDE.md", "README.md", "pyproject.toml"):
                (root / name).write_text("x", encoding="utf-8")
            tests_dir = root / "tests"
            tests_dir.mkdir()
            (tests_dir / "test_readme_claims.py").write_text("x", encoding="utf-8")
            for name in (
                "palace.py", "searcher.py", "miner.py", "convo_miner.py",
                "mcp_server.py", "knowledge_graph.py", "hooks_cli.py",
                "split_mega_files.py",
            ):
                (pkg / name).write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "Study this repo and identify the core memory store, "
                "ingestion/retrieval architecture, hooks/plugins, and first files.",
                index_path=root / "missing-index.json",
            )

            paths = [
                Path(m.payload.get("file_path", "")).name
                for m in bundle.moves
                if m.kind == "read"
            ]
            for expected in ("palace.py", "searcher.py", "miner.py", "mcp_server.py", "hooks_cli.py"):
                self.assertIn(expected, paths)
            if "split_mega_files.py" in paths:
                self.assertLess(paths.index("palace.py"), paths.index("split_mega_files.py"))

    def test_predict_openai_agents_core_sdk_files_beat_peripheral_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            agents = root / "src" / "agents"
            (agents / "run_internal").mkdir(parents=True)
            (agents / "tracing").mkdir()
            (agents / "extensions" / "experimental" / "codex").mkdir(parents=True)
            (agents / "sandbox").mkdir()
            for name in ("AGENTS.md", "README.md", "pyproject.toml"):
                (root / name).write_text("x", encoding="utf-8")
            for rel in (
                "agent.py", "run.py", "tool.py",
                "run_internal/tool_execution.py",
                "tracing/model_tracing.py",
                "mcp/util.py",
                "extensions/experimental/codex/thread.py",
                "sandbox/files.py",
            ):
                (agents / rel).parent.mkdir(parents=True, exist_ok=True)
                (agents / rel).write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "Study this repo and identify the core SDK architecture, "
                "tracing/model/tool execution entrypoints, and first files.",
                index_path=root / "missing-index.json",
            )

            rel_paths = [
                Path(m.payload.get("file_path", "")).resolve().relative_to(root.resolve()).as_posix()
                for m in bundle.moves
                if m.kind == "read"
            ]
            for expected in (
                "src/agents/agent.py",
                "src/agents/run.py",
                "src/agents/tool.py",
                "src/agents/run_internal/tool_execution.py",
                "src/agents/tracing/model_tracing.py",
                "src/agents/mcp/util.py",
            ):
                self.assertIn(expected, rel_paths)
            if "src/agents/extensions/experimental/codex/thread.py" in rel_paths:
                self.assertLess(
                    rel_paths.index("src/agents/run.py"),
                    rel_paths.index("src/agents/extensions/experimental/codex/thread.py"),
                )

    def test_predict_selected_bridge_header_adds_companion_implementation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logic = root / "src" / "logic"
            tools = root / "tools"
            logic.mkdir(parents=True)
            tools.mkdir()
            for name in ("CLAUDE.md", "README.md", "CMakeLists.txt"):
                (root / name).write_text("x", encoding="utf-8")
            (logic / "problog_bridge.h").write_text("x", encoding="utf-8")
            (logic / "problog_bridge.cpp").write_text("x", encoding="utf-8")
            (tools / "problog_bridge.py").write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "study the Prolog and ProbLog bridge architecture",
                index_path=root / "missing-index.json",
            )

            rel_paths = [
                Path(m.payload.get("file_path", "")).resolve().relative_to(root.resolve()).as_posix()
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertIn("src/logic/problog_bridge.h", rel_paths)
            self.assertIn("src/logic/problog_bridge.cpp", rel_paths)
            self.assertIn("tools/problog_bridge.py", rel_paths)

    def test_predict_backend_contract_adds_adjacent_concrete_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "mempalace"
            backends = pkg / "backends"
            backends.mkdir(parents=True)
            for name in ("CLAUDE.md", "README.md", "pyproject.toml"):
                (root / name).write_text("x", encoding="utf-8")
            for rel in (
                pkg / "palace.py",
                pkg / "searcher.py",
                backends / "base.py",
                backends / "chroma.py",
            ):
                rel.write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "Study memory storage and retrieval backend architecture",
                index_path=root / "missing-index.json",
            )

            rel_paths = [
                Path(m.payload.get("file_path", "")).resolve().relative_to(root.resolve()).as_posix()
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertIn("mempalace/backends/base.py", rel_paths)
            self.assertIn("mempalace/backends/chroma.py", rel_paths)

    def test_predict_current_structure_beats_stale_corpus_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("CLAUDE.md", "AGENTS.md", "README.md", "pyproject.toml", "CMakeLists.txt"):
                (root / name).write_text("x", encoding="utf-8")
            for name in (
                "folder_to_doc.py", "analysis_engine.py", "c_core_runtime.py",
                "report_sections.py", "build_c_core.py", "plans.md",
            ):
                (root / name).write_text("x", encoding="utf-8")
            index = {
                "top_reads_per_project": {
                    move_predictor._project_key(tmp): [
                        {"path": str(root / "plans.md"), "count": 20, "frequency": 1.0},
                    ],
                },
            }
            index_path = root / "first_moves_index.json"
            index_path.write_text(json.dumps(index), encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "Study this repo and identify the core data-analysis/report-generation "
                "flow and build entrypoints.",
                index_path=index_path,
            )

            paths = [
                Path(m.payload.get("file_path", "")).name
                for m in bundle.moves
                if m.kind == "read"
            ]
            for expected in (
                "folder_to_doc.py", "analysis_engine.py", "c_core_runtime.py",
                "report_sections.py", "build_c_core.py",
            ):
                self.assertIn(expected, paths)
                if "plans.md" in paths:
                    self.assertLess(paths.index(expected), paths.index("plans.md"))

    def test_predict_uses_current_readme_architecture_file_mentions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "core").mkdir()
            for name in ("CLAUDE.md", "AGENTS.md", "pyproject.toml"):
                (root / name).write_text("x", encoding="utf-8")
            (root / "README.md").write_text(
                "Architecture map:\n"
                "- `core/pipeline_runner.cpp` owns dispatch.\n"
                "- `c_core_module.cpp` exposes bindings.\n"
                "- `analysis_engine.py` drives runtime decisions.\n"
                "- `excel_writer.py` renders reports.\n",
                encoding="utf-8",
            )
            for rel in (
                "core/pipeline_runner.cpp",
                "c_core_module.cpp",
                "analysis_engine.py",
                "excel_writer.py",
                "misc_unrelated.py",
            ):
                (root / rel).write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "study this repo architecture after refactor",
                index_path=root / "missing-index.json",
            )

            rel_paths = [
                Path(m.payload.get("file_path", "")).resolve().relative_to(root.resolve()).as_posix()
                for m in bundle.moves
                if m.kind == "read"
            ]
            for expected in (
                "core/pipeline_runner.cpp",
                "c_core_module.cpp",
                "analysis_engine.py",
                "excel_writer.py",
            ):
                self.assertIn(expected, rel_paths)
            self.assertTrue(any(
                "mentioned in README.md architecture notes" in m.reason
                for m in bundle.moves
            ))

    def test_doc_file_mentions_build_basename_index_once(self):
        old_iter = move_predictor._iter_source_files
        old_structure_cache = dict(move_predictor._STRUCTURE_CACHE)
        old_fingerprint_cache = dict(move_predictor._FINGERPRINT_CACHE)
        old_repo_fingerprint = move_predictor._repo_fingerprint
        calls = 0
        try:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.clear()
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "src").mkdir()
                (root / "README.md").write_text(
                    "Architecture: `alpha.py`, `beta.py`, `gamma.py`.\n",
                    encoding="utf-8",
                )
                for name in ("alpha.py", "beta.py", "gamma.py"):
                    (root / "src" / name).write_text("x", encoding="utf-8")

                def counting_iter(*args, **kwargs):
                    nonlocal calls
                    calls += 1
                    return old_iter(*args, **kwargs)

                move_predictor._iter_source_files = counting_iter
                move_predictor._repo_fingerprint = lambda _root: "stable-test-fingerprint"
                mentioned = move_predictor._doc_mentioned_project_files(str(root), limit=8)
        finally:
            move_predictor._iter_source_files = old_iter
            move_predictor._repo_fingerprint = old_repo_fingerprint
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._STRUCTURE_CACHE.update(old_structure_cache)
            move_predictor._FINGERPRINT_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.update(old_fingerprint_cache)

        self.assertEqual(calls, 1)
        self.assertEqual(
            {Path(path).name for path, _doc in mentioned},
            {"alpha.py", "beta.py", "gamma.py"},
        )

    def test_doc_file_mentions_skip_url_and_unix_placeholder_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            target = root / "src" / "real_module.py"
            target.write_text("x", encoding="utf-8")
            (root / "README.md").write_text(
                "See https://github.com/example/project and "
                "https://mempalaceofficial.com/guide/hooks.html. "
                "Do not probe /path/to/example.js. Read `real_module.py`.\n",
                encoding="utf-8",
            )

            mentioned = move_predictor._doc_mentioned_project_files(str(root), limit=8)

        self.assertEqual(mentioned, [(str(target), "README.md")])

    def test_cached_source_files_reuses_complete_test_including_scan_for_narrower_request(self):
        old_iter = move_predictor._iter_source_files
        old_structure_cache = dict(move_predictor._STRUCTURE_CACHE)
        old_fingerprint_cache = dict(move_predictor._FINGERPRINT_CACHE)
        old_repo_fingerprint = move_predictor._repo_fingerprint
        calls = 0
        try:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.clear()
            move_predictor._repo_fingerprint = lambda _root: "stable-test-fingerprint"
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "src").mkdir()
                (root / "tests").mkdir()
                (root / "README.md").write_text("project", encoding="utf-8")
                app = root / "src" / "app.py"
                test_app = root / "tests" / "test_app.py"
                app.write_text("x", encoding="utf-8")
                test_app.write_text("x", encoding="utf-8")

                def counting_iter(*args, **kwargs):
                    nonlocal calls
                    calls += 1
                    return old_iter(*args, **kwargs)

                move_predictor._iter_source_files = counting_iter
                first_files, _fp1, first_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=20,
                    include_tests=True,
                )
                second_files, _fp2, second_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=50,
                    include_tests=False,
                )
        finally:
            move_predictor._iter_source_files = old_iter
            move_predictor._repo_fingerprint = old_repo_fingerprint
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._STRUCTURE_CACHE.update(old_structure_cache)
            move_predictor._FINGERPRINT_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.update(old_fingerprint_cache)

        self.assertFalse(first_hit)
        self.assertTrue(second_hit)
        self.assertEqual(calls, 1)
        self.assertIn(app, first_files)
        self.assertIn(test_app, first_files)
        self.assertEqual(second_files, [app])

    def test_cached_source_files_rescans_incomplete_smaller_scan(self):
        old_iter = move_predictor._iter_source_files
        old_structure_cache = dict(move_predictor._STRUCTURE_CACHE)
        old_fingerprint_cache = dict(move_predictor._FINGERPRINT_CACHE)
        old_repo_fingerprint = move_predictor._repo_fingerprint
        calls = 0
        try:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.clear()
            move_predictor._repo_fingerprint = lambda _root: "stable-test-fingerprint"
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "src").mkdir()
                (root / "README.md").write_text("project", encoding="utf-8")
                first = root / "src" / "a.py"
                second = root / "src" / "b.py"
                first.write_text("x", encoding="utf-8")
                second.write_text("x", encoding="utf-8")

                def counting_iter(*args, **kwargs):
                    nonlocal calls
                    calls += 1
                    return old_iter(*args, **kwargs)

                move_predictor._iter_source_files = counting_iter
                limited_files, _fp1, limited_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=1,
                    include_tests=True,
                )
                full_files, _fp2, full_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=20,
                    include_tests=True,
                )
        finally:
            move_predictor._iter_source_files = old_iter
            move_predictor._repo_fingerprint = old_repo_fingerprint
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._STRUCTURE_CACHE.update(old_structure_cache)
            move_predictor._FINGERPRINT_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.update(old_fingerprint_cache)

        self.assertFalse(limited_hit)
        self.assertFalse(full_hit)
        self.assertEqual(calls, 2)
        self.assertEqual(limited_files, [first])
        self.assertEqual(set(full_files), {first, second})

    def test_cached_source_files_rescans_when_filtered_incomplete_scan_is_short(self):
        old_iter = move_predictor._iter_source_files
        old_structure_cache = dict(move_predictor._STRUCTURE_CACHE)
        old_fingerprint_cache = dict(move_predictor._FINGERPRINT_CACHE)
        old_repo_fingerprint = move_predictor._repo_fingerprint
        calls = 0
        try:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.clear()
            move_predictor._repo_fingerprint = lambda _root: "stable-test-fingerprint"
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "src").mkdir()
                (root / "tests").mkdir()
                (root / "README.md").write_text("project", encoding="utf-8")
                test_app = root / "tests" / "test_app.py"
                first = root / "src" / "a.py"
                second = root / "src" / "b.py"
                for path in (test_app, first, second):
                    path.write_text("x", encoding="utf-8")

                def fake_iter(_project_root, max_files, *, include_tests=True):
                    nonlocal calls
                    calls += 1
                    paths = [test_app, first, second] if include_tests else [first, second]
                    for path in paths[:max_files]:
                        yield path

                move_predictor._iter_source_files = fake_iter
                broad_files, _fp1, broad_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=2,
                    include_tests=True,
                )
                narrow_files, _fp2, narrow_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=2,
                    include_tests=False,
                )
        finally:
            move_predictor._iter_source_files = old_iter
            move_predictor._repo_fingerprint = old_repo_fingerprint
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._STRUCTURE_CACHE.update(old_structure_cache)
            move_predictor._FINGERPRINT_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.update(old_fingerprint_cache)

        self.assertFalse(broad_hit)
        self.assertFalse(narrow_hit)
        self.assertEqual(calls, 2)
        self.assertEqual(broad_files, [test_app, first])
        self.assertEqual(narrow_files, [first, second])

    def test_cached_source_files_invalidates_when_untracked_source_is_added(self):
        old_structure_cache = dict(move_predictor._STRUCTURE_CACHE)
        old_fingerprint_cache = dict(move_predictor._FINGERPRINT_CACHE)
        try:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.clear()
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)

                def git(*args):
                    try:
                        proc = subprocess.run(
                            ["git", *args],
                            cwd=root,
                            capture_output=True,
                            text=True,
                            timeout=15,
                            check=False,
                        )
                    except FileNotFoundError:
                        self.skipTest("git is not available")
                    if proc.returncode != 0:
                        self.fail(f"git {' '.join(args)} failed: {proc.stderr}")
                    return proc

                git("init")
                (root / "src").mkdir()
                (root / "README.md").write_text("project", encoding="utf-8")
                existing = root / "src" / "existing.py"
                existing.write_text("x", encoding="utf-8")
                git("add", ".")
                git(
                    "-c", "user.email=first-moves@example.invalid",
                    "-c", "user.name=First Moves Test",
                    "commit", "-m", "init",
                )

                first_db_fp = first_moves_db._repo_fingerprint(str(root))
                first_files, _fp1, first_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=20,
                    include_tests=True,
                )

                added = root / "added_untracked.py"
                added.write_text("x", encoding="utf-8")

                second_db_fp = first_moves_db._repo_fingerprint(str(root))
                second_files, _fp2, second_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=20,
                    include_tests=True,
                )
        finally:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._STRUCTURE_CACHE.update(old_structure_cache)
            move_predictor._FINGERPRINT_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.update(old_fingerprint_cache)

        self.assertIsNotNone(first_db_fp)
        self.assertIsNotNone(second_db_fp)
        self.assertNotEqual(first_db_fp, second_db_fp)
        self.assertFalse(first_hit)
        self.assertFalse(second_hit)
        self.assertIn(existing, first_files)
        self.assertNotIn(added, first_files)
        self.assertIn(added, second_files)

    def test_repo_fingerprint_invalidates_when_tracked_c_core_source_is_removed(self):
        old_fingerprint_cache = dict(move_predictor._FINGERPRINT_CACHE)
        try:
            move_predictor._FINGERPRINT_CACHE.clear()
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)

                def git(*args):
                    try:
                        proc = subprocess.run(
                            ["git", *args],
                            cwd=root,
                            capture_output=True,
                            text=True,
                            timeout=15,
                            check=False,
                        )
                    except FileNotFoundError:
                        self.skipTest("git is not available")
                    if proc.returncode != 0:
                        self.fail(f"git {' '.join(args)} failed: {proc.stderr}")
                    return proc

                git("init")
                c_core = root / "c_core" / "src"
                c_core.mkdir(parents=True)
                (root / "README.md").write_text("project", encoding="utf-8")
                facade = c_core / "runtime_facade.cpp"
                facade.write_text("x", encoding="utf-8")
                git("add", ".")
                git(
                    "-c", "user.email=first-moves@example.invalid",
                    "-c", "user.name=First Moves Test",
                    "commit", "-m", "init",
                )

                first_db_fp = first_moves_db._repo_fingerprint(str(root))
                first_predictor_fp = move_predictor._repo_fingerprint(str(root))

                facade.unlink()

                second_db_fp = first_moves_db._repo_fingerprint(str(root))
                second_predictor_fp = move_predictor._repo_fingerprint(str(root))
        finally:
            move_predictor._FINGERPRINT_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.update(old_fingerprint_cache)

        self.assertIsNotNone(first_db_fp)
        self.assertIsNotNone(second_db_fp)
        self.assertNotEqual(first_db_fp, second_db_fp)
        self.assertNotEqual(first_predictor_fp, second_predictor_fp)

    def test_cached_source_files_invalidates_when_nested_untracked_source_is_added(self):
        old_structure_cache = dict(move_predictor._STRUCTURE_CACHE)
        old_fingerprint_cache = dict(move_predictor._FINGERPRINT_CACHE)
        try:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.clear()
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)

                def git(*args):
                    try:
                        proc = subprocess.run(
                            ["git", *args],
                            cwd=root,
                            capture_output=True,
                            text=True,
                            timeout=15,
                            check=False,
                        )
                    except FileNotFoundError:
                        self.skipTest("git is not available")
                    if proc.returncode != 0:
                        self.fail(f"git {' '.join(args)} failed: {proc.stderr}")
                    return proc

                git("init")
                package = root / "src" / "pkg"
                package.mkdir(parents=True)
                (root / "README.md").write_text("project", encoding="utf-8")
                existing = package / "__init__.py"
                existing.write_text("x", encoding="utf-8")
                git("add", ".")
                git(
                    "-c", "user.email=first-moves@example.invalid",
                    "-c", "user.name=First Moves Test",
                    "commit", "-m", "init",
                )

                first_db_fp = first_moves_db._repo_fingerprint(str(root))
                first_files, _fp1, first_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=20,
                    include_tests=True,
                )

                added = package / "added_nested.py"
                added.write_text("x", encoding="utf-8")

                second_db_fp = first_moves_db._repo_fingerprint(str(root))
                second_files, _fp2, second_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=20,
                    include_tests=True,
                )
        finally:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._STRUCTURE_CACHE.update(old_structure_cache)
            move_predictor._FINGERPRINT_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.update(old_fingerprint_cache)

        self.assertIsNotNone(first_db_fp)
        self.assertIsNotNone(second_db_fp)
        self.assertNotEqual(first_db_fp, second_db_fp)
        self.assertFalse(first_hit)
        self.assertFalse(second_hit)
        self.assertIn(existing, first_files)
        self.assertNotIn(added, first_files)
        self.assertIn(added, second_files)

    def test_cached_source_files_refreshes_quick_state_after_nested_scan(self):
        old_structure_cache = dict(move_predictor._STRUCTURE_CACHE)
        old_fingerprint_cache = dict(move_predictor._FINGERPRINT_CACHE)
        try:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.clear()
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)

                def git(*args):
                    try:
                        proc = subprocess.run(
                            ["git", *args],
                            cwd=root,
                            capture_output=True,
                            text=True,
                            timeout=15,
                            check=False,
                        )
                    except FileNotFoundError:
                        self.skipTest("git is not available")
                    if proc.returncode != 0:
                        self.fail(f"git {' '.join(args)} failed: {proc.stderr}")
                    return proc

                git("init")
                package = root / "src" / "pkg"
                package.mkdir(parents=True)
                (root / "README.md").write_text("project", encoding="utf-8")
                existing = package / "__init__.py"
                existing.write_text("x", encoding="utf-8")
                git("add", ".")
                git(
                    "-c", "user.email=first-moves@example.invalid",
                    "-c", "user.name=First Moves Test",
                    "commit", "-m", "init",
                )

                files, fingerprint, cache_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=20,
                    include_tests=True,
                )
                cache_key = move_predictor._path_key(root)
                cached = move_predictor._FINGERPRINT_CACHE[cache_key]
                quick_state = move_predictor._fingerprint_quick_state(root)
        finally:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._STRUCTURE_CACHE.update(old_structure_cache)
            move_predictor._FINGERPRINT_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.update(old_fingerprint_cache)

        self.assertFalse(cache_hit)
        self.assertEqual(cached[1], fingerprint)
        self.assertEqual(cached[2], quick_state)
        self.assertIn(existing, files)

    def test_cached_source_files_ignores_untracked_irrelevant_file(self):
        old_structure_cache = dict(move_predictor._STRUCTURE_CACHE)
        old_fingerprint_cache = dict(move_predictor._FINGERPRINT_CACHE)
        try:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.clear()
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)

                def git(*args):
                    try:
                        proc = subprocess.run(
                            ["git", *args],
                            cwd=root,
                            capture_output=True,
                            text=True,
                            timeout=15,
                            check=False,
                        )
                    except FileNotFoundError:
                        self.skipTest("git is not available")
                    if proc.returncode != 0:
                        self.fail(f"git {' '.join(args)} failed: {proc.stderr}")
                    return proc

                git("init")
                (root / "src").mkdir()
                (root / "README.md").write_text("project", encoding="utf-8")
                existing = root / "src" / "existing.py"
                existing.write_text("x", encoding="utf-8")
                git("add", ".")
                git(
                    "-c", "user.email=first-moves@example.invalid",
                    "-c", "user.name=First Moves Test",
                    "commit", "-m", "init",
                )

                first_db_fp = first_moves_db._repo_fingerprint(str(root))
                first_files, _fp1, first_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=20,
                    include_tests=True,
                )

                scratch = root / "scratch.tmp"
                scratch.write_text("x", encoding="utf-8")

                second_db_fp = first_moves_db._repo_fingerprint(str(root))
                second_files, _fp2, second_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=20,
                    include_tests=True,
                )
        finally:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._STRUCTURE_CACHE.update(old_structure_cache)
            move_predictor._FINGERPRINT_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.update(old_fingerprint_cache)

        self.assertEqual(first_db_fp, second_db_fp)
        self.assertFalse(first_hit)
        self.assertTrue(second_hit)
        self.assertEqual(first_files, second_files)
        self.assertIn(existing, second_files)

    def test_cached_source_files_ignores_untracked_generated_source_file(self):
        old_structure_cache = dict(move_predictor._STRUCTURE_CACHE)
        old_fingerprint_cache = dict(move_predictor._FINGERPRINT_CACHE)
        try:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.clear()
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)

                def git(*args):
                    try:
                        proc = subprocess.run(
                            ["git", *args],
                            cwd=root,
                            capture_output=True,
                            text=True,
                            timeout=15,
                            check=False,
                        )
                    except FileNotFoundError:
                        self.skipTest("git is not available")
                    if proc.returncode != 0:
                        self.fail(f"git {' '.join(args)} failed: {proc.stderr}")
                    return proc

                git("init")
                package = root / "src" / "pkg"
                package.mkdir(parents=True)
                (root / "README.md").write_text("project", encoding="utf-8")
                existing = package / "client.ts"
                existing.write_text("x", encoding="utf-8")
                git("add", ".")
                git(
                    "-c", "user.email=first-moves@example.invalid",
                    "-c", "user.name=First Moves Test",
                    "commit", "-m", "init",
                )

                first_db_fp = first_moves_db._repo_fingerprint(str(root))
                first_files, _fp1, first_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=20,
                    include_tests=True,
                )

                generated = package / "client.generated.ts"
                generated.write_text("x", encoding="utf-8")

                second_db_fp = first_moves_db._repo_fingerprint(str(root))
                second_files, _fp2, second_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=20,
                    include_tests=True,
                )
        finally:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._STRUCTURE_CACHE.update(old_structure_cache)
            move_predictor._FINGERPRINT_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.update(old_fingerprint_cache)

        self.assertEqual(first_db_fp, second_db_fp)
        self.assertFalse(first_hit)
        self.assertTrue(second_hit)
        self.assertEqual(first_files, second_files)
        self.assertIn(existing, second_files)
        self.assertNotIn(generated, second_files)

    def test_cached_source_files_ignores_non_git_generated_source_file(self):
        old_structure_cache = dict(move_predictor._STRUCTURE_CACHE)
        old_fingerprint_cache = dict(move_predictor._FINGERPRINT_CACHE)
        try:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.clear()
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                package = root / "src" / "pkg"
                package.mkdir(parents=True)
                (root / "README.md").write_text("project", encoding="utf-8")
                existing = package / "client.ts"
                existing.write_text("x", encoding="utf-8")

                first_db_fp = first_moves_db._repo_fingerprint(str(root))
                first_files, _fp1, first_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=20,
                    include_tests=True,
                )

                generated = package / "client.generated.ts"
                generated.write_text("x", encoding="utf-8")

                second_db_fp = first_moves_db._repo_fingerprint(str(root))
                second_files, _fp2, second_hit = move_predictor._cached_source_files(
                    str(root),
                    max_files=20,
                    include_tests=True,
                )
        finally:
            move_predictor._STRUCTURE_CACHE.clear()
            move_predictor._STRUCTURE_CACHE.update(old_structure_cache)
            move_predictor._FINGERPRINT_CACHE.clear()
            move_predictor._FINGERPRINT_CACHE.update(old_fingerprint_cache)

        self.assertIsNotNone(first_db_fp)
        self.assertEqual(first_db_fp, second_db_fp)
        self.assertFalse(first_hit)
        self.assertTrue(second_hit)
        self.assertEqual(first_files, second_files)
        self.assertIn(existing, second_files)
        self.assertNotIn(generated, second_files)

    def test_predict_notes_stale_local_history_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("CLAUDE.md", "README.md", "stale.py"):
                (root / name).write_text("x", encoding="utf-8")
            self.assertTrue(first_moves_db.record_prefetch(
                project_root=str(root),
                session_id="s1",
                prompt_sha256="abc",
                intent="explore",
                paths=[str(root / "stale.py")],
                confidence=0.8,
            ))
            with sqlite3.connect(root / first_moves_db.DB_FILENAME) as conn:
                conn.execute(
                    "UPDATE first_moves_meta SET value = ? "
                    "WHERE key = 'repo_fingerprint'",
                    ("stale-fingerprint",),
                )

            bundle = move_predictor.predict(
                str(root),
                "study this repo after refactor",
                index_path=root / "missing-index.json",
            )

            self.assertIn(
                "local repo history skipped/penalized: repo fingerprint changed",
                bundle.notes,
            )
            self.assertFalse(any(
                Path(m.payload.get("file_path", "")).name == "stale.py"
                and "local repo history" in m.reason
                for m in bundle.moves
                if m.kind == "read"
            ))

    def test_predict_promotes_changed_source_files_after_refactor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def git(*args):
                try:
                    proc = subprocess.run(
                        ["git", *args],
                        cwd=root,
                        capture_output=True,
                        text=True,
                        timeout=15,
                        check=False,
                    )
                except FileNotFoundError:
                    self.skipTest("git is not available")
                if proc.returncode != 0:
                    self.fail(f"git {' '.join(args)} failed: {proc.stderr}")
                return proc

            git("init")
            c_core_src = root / "c_core" / "src"
            src = root / "src"
            c_core_src.mkdir(parents=True)
            src.mkdir()
            for name in ("CLAUDE.md", "AGENTS.md", "README.md"):
                (root / name).write_text("x", encoding="utf-8")
            dirty = c_core_src / "c_core_tool_calltree_facades.cpp"
            generated = src / "client.generated.ts"
            dirty.write_text("old", encoding="utf-8")
            generated.write_text("old", encoding="utf-8")
            git("add", ".")
            git(
                "-c", "user.email=first-moves@example.invalid",
                "-c", "user.name=First Moves Test",
                "commit", "-m", "init",
            )
            dirty.write_text("new", encoding="utf-8")
            generated.write_text("new", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "study direct repo analysis after refactoring",
                index_path=root / "missing-index.json",
            )

            rel_paths = [
                Path(m.payload.get("file_path", "")).resolve().relative_to(root.resolve()).as_posix()
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertIn("c_core/src/c_core_tool_calltree_facades.cpp", rel_paths)
            self.assertNotIn("src/client.generated.ts", rel_paths)
            self.assertIn("changed sources: 1 candidate(s)", bundle.notes)
            changed_move = next(
                m for m in bundle.moves
                if Path(m.payload.get("file_path", "")).name == dirty.name
            )
            self.assertEqual(changed_move.reason, "currently changed repo source (modified)")

    def test_predict_changed_sources_prefer_prompt_matches_for_generic_fix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def git(*args):
                try:
                    proc = subprocess.run(
                        ["git", *args],
                        cwd=root,
                        capture_output=True,
                        text=True,
                        timeout=15,
                        check=False,
                    )
                except FileNotFoundError:
                    self.skipTest("git is not available")
                if proc.returncode != 0:
                    self.fail(f"git {' '.join(args)} failed: {proc.stderr}")
                return proc

            git("init")
            ai = root / "ai_wrappers"
            team = root / "src" / "team_app"
            ai.mkdir()
            team.mkdir(parents=True)
            for name in ("CLAUDE.md", "AGENTS.md", "README.md"):
                (root / name).write_text("x", encoding="utf-8")
            unrelated = ai / "idle_watch_loop.py"
            target = team / "console_shell.cpp"
            unrelated.write_text("old", encoding="utf-8")
            target.write_text("old", encoding="utf-8")
            git("add", ".")
            git(
                "-c", "user.email=first-moves@example.invalid",
                "-c", "user.name=First Moves Test",
                "commit", "-m", "init",
            )
            unrelated.write_text("new", encoding="utf-8")
            target.write_text("new", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "fix team app console restore workflow",
                index_path=root / "missing-index.json",
            )

            rel_paths = [
                Path(m.payload.get("file_path", "")).resolve().relative_to(root.resolve()).as_posix()
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertIn("src/team_app/console_shell.cpp", rel_paths)
            self.assertNotIn("ai_wrappers/idle_watch_loop.py", rel_paths)
            self.assertIn("changed sources: 1 candidate(s)", bundle.notes)

    def test_predict_changed_sources_do_not_trigger_on_broad_analysis_terms(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def git(*args):
                try:
                    proc = subprocess.run(
                        ["git", *args],
                        cwd=root,
                        capture_output=True,
                        text=True,
                        timeout=15,
                        check=False,
                    )
                except FileNotFoundError:
                    self.skipTest("git is not available")
                if proc.returncode != 0:
                    self.fail(f"git {' '.join(args)} failed: {proc.stderr}")
                return proc

            git("init")
            c_core = root / "c_core" / "src"
            c_core.mkdir(parents=True)
            for name in ("CLAUDE.md", "AGENTS.md", "README.md", "CMakeLists.txt"):
                (root / name).write_text("x", encoding="utf-8")
            dirty = c_core / "c_core_tool_calltree_facades.cpp"
            dirty.write_text("old", encoding="utf-8")
            git("add", ".")
            git(
                "-c", "user.email=first-moves@example.invalid",
                "-c", "user.name=First Moves Test",
                "commit", "-m", "init",
            )
            dirty.write_text("new", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "Study this repo and identify the core data-analysis/report-generation flow",
                index_path=root / "missing-index.json",
            )

            rel_paths = [
                Path(m.payload.get("file_path", "")).resolve().relative_to(root.resolve()).as_posix()
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertNotIn("c_core/src/c_core_tool_calltree_facades.cpp", rel_paths)
            self.assertNotIn("changed sources: 1 candidate(s)", bundle.notes)

    def test_predict_changed_sources_ignore_generic_current_compare_stale_terms(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def git(*args):
                try:
                    proc = subprocess.run(
                        ["git", *args],
                        cwd=root,
                        capture_output=True,
                        text=True,
                        timeout=15,
                        check=False,
                    )
                except FileNotFoundError:
                    self.skipTest("git is not available")
                if proc.returncode != 0:
                    self.fail(f"git {' '.join(args)} failed: {proc.stderr}")
                return proc

            git("init")
            team_app = root / "src" / "team_app"
            team_app.mkdir(parents=True)
            for name in ("CLAUDE.md", "AGENTS.md", "README.md", "CMakeLists.txt"):
                (root / name).write_text("x", encoding="utf-8")
            dirty = team_app / "app_window_console_sync.cpp"
            dirty.write_text("old", encoding="utf-8")
            git("add", ".")
            git(
                "-c", "user.email=first-moves@example.invalid",
                "-c", "user.name=First Moves Test",
                "commit", "-m", "init",
            )
            dirty.write_text("new", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "compare current cache strategy against stale conversation findings",
                index_path=root / "missing-index.json",
            )

            rel_paths = [
                Path(m.payload.get("file_path", "")).resolve().relative_to(root.resolve()).as_posix()
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertNotIn("src/team_app/app_window_console_sync.cpp", rel_paths)
            self.assertFalse(any("changed sources:" in note for note in bundle.notes))

    def test_predict_cache_token_prompt_pins_cache_core_before_tests(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mcp = root / "src" / "mcp"
            hooks = mcp / "hooks"
            scripts = root / "scripts"
            hooks.mkdir(parents=True)
            scripts.mkdir()
            for name in ("CLAUDE.md", "AGENTS.md", "README.md", "CMakeLists.txt"):
                (root / name).write_text("x", encoding="utf-8")
            for rel in (
                mcp / "tool_cache.py",
                mcp / "codex_workflow_audit.py",
                hooks / "codex_cache_bridge.py",
                hooks / "pretool_cache_hook.py",
                mcp / "test_codex_cache_bridge.py",
                scripts / "benchmark_codex_token_usage.py",
                scripts / "run_with_digest.py",
            ):
                rel.write_text("x", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "improve cache hit rate and token savings for the Codex cache system",
                index_path=root / "missing-index.json",
            )

            rel_paths = [
                Path(m.payload.get("file_path", "")).resolve().relative_to(root.resolve()).as_posix()
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertIn("src/mcp/tool_cache.py", rel_paths)
            self.assertIn("src/mcp/hooks/codex_cache_bridge.py", rel_paths)
            self.assertIn("src/mcp/codex_workflow_audit.py", rel_paths)
            self.assertIn("scripts/run_with_digest.py", rel_paths)
            self.assertNotIn("src/mcp/test_codex_cache_bridge.py", rel_paths)

    def test_predict_first_moves_cache_prompt_ignores_unrelated_dirty_cache_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def git(*args):
                try:
                    proc = subprocess.run(
                        ["git", *args],
                        cwd=root,
                        capture_output=True,
                        text=True,
                        timeout=15,
                        check=False,
                    )
                except FileNotFoundError:
                    self.skipTest("git is not available")
                if proc.returncode != 0:
                    self.fail(f"git {' '.join(args)} failed: {proc.stderr}")
                return proc

            git("init")
            mcp = root / "src" / "mcp"
            hooks = mcp / "hooks"
            scripts = root / "scripts"
            tests = root / "tests"
            hooks.mkdir(parents=True)
            scripts.mkdir()
            tests.mkdir()
            for name in ("CLAUDE.md", "AGENTS.md", "README.md", "CMakeLists.txt"):
                (root / name).write_text("x", encoding="utf-8")
            for rel in (
                mcp / "move_predictor.py",
                mcp / "first_moves_db.py",
                mcp / "codex_preflight.py",
                mcp / "session_start_hook.py",
                mcp / "wizard_mcp_server.py",
                hooks / "first_moves_hook.py",
                hooks / "first_moves_hit_tracker_hook.py",
                hooks / "codex_cache_bridge.py",
                scripts / "ab_test_first_moves.py",
                tests / "test_first_moves.py",
            ):
                rel.write_text("old", encoding="utf-8")
            git("add", ".")
            git(
                "-c", "user.email=first-moves@example.invalid",
                "-c", "user.name=First Moves Test",
                "commit", "-m", "init",
            )
            (hooks / "codex_cache_bridge.py").write_text("new", encoding="utf-8")

            bundle = move_predictor.predict(
                tmp,
                "explain wizard-codex.first_moves_predict hooks, cache freshness, "
                "Codex preflight, and tests",
                index_path=root / "missing-index.json",
            )

            paths = [
                Path(m.payload.get("file_path", "")).name
                for m in bundle.moves
                if m.kind == "read"
            ]
            self.assertIn("first_moves_hook.py", paths)
            self.assertIn("first_moves_hit_tracker_hook.py", paths)
            self.assertIn("codex_preflight.py", paths)
            self.assertFalse(any("changed sources:" in note for note in bundle.notes))
            self.assertFalse(any(
                Path(m.payload.get("file_path", "")).name == "codex_cache_bridge.py"
                and str(m.reason).startswith("currently changed repo source")
                for m in bundle.moves
                if m.kind == "read"
            ))

    def test_predict_uses_project_shard_before_legacy_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "from_shard.py"
            legacy = root / "legacy.py"
            target.write_text("x", encoding="utf-8")
            legacy.write_text("x", encoding="utf-8")
            shard_root = root / "data" / "first_moves"
            shard_project = shard_root / "projects" / (
                move_predictor._project_shard_id(str(root)) + ".json"
            )
            shard_project.parent.mkdir(parents=True)
            project_key = os.path.normcase(os.path.normpath(str(root)))
            (shard_root / "manifest.json").write_text(json.dumps({
                "version": 1,
                "projects": {
                    project_key: {"path": f"projects/{shard_project.name}"},
                },
            }), encoding="utf-8")
            shard_project.write_text(json.dumps({
                "version": 1,
                "project_root": project_key,
                "top_reads": [{"path": str(target), "count": 3, "frequency": 1.0}],
            }), encoding="utf-8")
            index_path = root / "legacy_index.json"
            index_path.write_text(json.dumps({
                "top_reads_per_project": {
                    project_key: [{"path": str(legacy), "count": 3, "frequency": 1.0}],
                },
            }), encoding="utf-8")
            old_root = move_predictor.DEFAULT_SHARD_ROOT
            try:
                move_predictor.DEFAULT_SHARD_ROOT = shard_root
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._PROJECT_SHARD_CACHE.clear()
                bundle = move_predictor.predict(
                    str(root), "study this repo", index_path=index_path,
                    use_current_structure=False,
                )
            finally:
                move_predictor.DEFAULT_SHARD_ROOT = old_root
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._PROJECT_SHARD_CACHE.clear()

            paths = [m.payload.get("file_path") for m in bundle.moves if m.kind == "read"]
            self.assertIn(str(target), paths)
            self.assertNotIn(str(legacy), paths)

    def test_predict_filters_cross_project_top_reads(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as other_tmp:
            root = Path(tmp)
            target = root / "inside.py"
            outside = Path(other_tmp) / "outside.py"
            target.write_text("x", encoding="utf-8")
            outside.write_text("x", encoding="utf-8")
            project_key = os.path.normcase(os.path.normpath(str(root)))
            index_path = root / "index.json"
            index_path.write_text(json.dumps({
                "top_reads_per_project": {
                    project_key: [
                        {"path": str(outside), "count": 3, "frequency": 1.0},
                        {"path": str(target), "count": 3, "frequency": 1.0},
                    ],
                },
            }), encoding="utf-8")

            bundle = move_predictor.predict(
                str(root), "study this repo", index_path=index_path,
                use_current_structure=False,
            )

            paths = [m.payload.get("file_path") for m in bundle.moves if m.kind == "read"]
            self.assertIn(str(target), paths)
            self.assertNotIn(str(outside), paths)

    def test_predict_rejects_suffix_only_legacy_project_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "wrong_project.py"
            target.write_text("x", encoding="utf-8")
            project_key = os.path.normcase(os.path.normpath(str(root)))
            index_path = root / "index.json"
            index_path.write_text(json.dumps({
                "top_reads_per_project": {
                    f"stale-{project_key}": [
                        {"path": str(target), "count": 3, "frequency": 1.0},
                    ],
                },
            }), encoding="utf-8")

            bundle = move_predictor.predict(
                str(root), "study this repo", index_path=index_path,
                use_current_structure=False,
            )

            paths = [m.payload.get("file_path") for m in bundle.moves if m.kind == "read"]
            self.assertNotIn(str(target), paths)

    def test_project_shard_rejects_suffix_only_project_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "wrong_shard.py"
            target.write_text("x", encoding="utf-8")
            shard_root = root / "data" / "first_moves"
            shard_project = shard_root / "projects" / "wrong.json"
            shard_project.parent.mkdir(parents=True)
            project_key = os.path.normcase(os.path.normpath(str(root)))
            (shard_root / "manifest.json").write_text(json.dumps({
                "version": 1,
                "projects": {
                    f"stale-{project_key}": {"path": "projects/wrong.json"},
                },
            }), encoding="utf-8")
            shard_project.write_text(json.dumps({
                "version": 1,
                "project_root": f"stale-{project_key}",
                "top_reads": [{"path": str(target), "count": 3, "frequency": 1.0}],
            }), encoding="utf-8")
            old_root = move_predictor.DEFAULT_SHARD_ROOT
            try:
                move_predictor.DEFAULT_SHARD_ROOT = shard_root
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._PROJECT_SHARD_CACHE.clear()
                bundle = move_predictor.predict(
                    str(root), "study this repo",
                    index_path=root / "missing-index.json",
                    use_current_structure=False,
                )
            finally:
                move_predictor.DEFAULT_SHARD_ROOT = old_root
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._PROJECT_SHARD_CACHE.clear()

            paths = [m.payload.get("file_path") for m in bundle.moves if m.kind == "read"]
            self.assertNotIn(str(target), paths)

    def test_predict_filters_cross_project_local_history(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as other_tmp:
            root = Path(tmp)
            target = root / "inside.py"
            outside = Path(other_tmp) / "outside.py"
            target.write_text("x", encoding="utf-8")
            outside.write_text("x", encoding="utf-8")
            old_recent = first_moves_db.recent_path_frequencies
            old_freshness = first_moves_db.local_history_freshness
            try:
                first_moves_db.recent_path_frequencies = lambda _root: {
                    str(outside): 1.0,
                    str(target): 1.0,
                }
                first_moves_db.local_history_freshness = lambda _root: {
                    "local_history_fingerprint_matches": True,
                }
                bundle = move_predictor.predict(
                    str(root), "study this repo",
                    index_path=root / "missing-index.json",
                    use_current_structure=False,
                )
            finally:
                first_moves_db.recent_path_frequencies = old_recent
                first_moves_db.local_history_freshness = old_freshness

            paths = [m.payload.get("file_path") for m in bundle.moves if m.kind == "read"]
            self.assertIn(str(target), paths)
            self.assertNotIn(str(outside), paths)

    def test_project_shard_cooccurrence_falls_back_to_legacy_missing_keys(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as other_tmp:
            root = Path(tmp)
            mid = root / "mid.py"
            partner = root / "partner.py"
            top = root / "top.py"
            for path in (mid, partner, top):
                path.write_text("x", encoding="utf-8")
            outside = Path(other_tmp) / "outside_partner.py"
            outside.write_text("x", encoding="utf-8")
            (root / ".first_moves.json").write_text(json.dumps({
                "version": 1,
                "always_read": [str(mid)],
            }), encoding="utf-8")
            shard_root = root / "data" / "first_moves"
            shard_project = shard_root / "projects" / (
                move_predictor._project_shard_id(str(root)) + ".json"
            )
            shard_project.parent.mkdir(parents=True)
            project_key = os.path.normcase(os.path.normpath(str(root)))
            mid_key = os.path.normcase(os.path.normpath(str(mid)))
            top_key = os.path.normcase(os.path.normpath(str(top)))
            (shard_root / "manifest.json").write_text(json.dumps({
                "version": 1,
                "projects": {project_key: {"path": f"projects/{shard_project.name}"}},
            }), encoding="utf-8")
            shard_project.write_text(json.dumps({
                "version": 1,
                "project_root": project_key,
                "top_reads": [{"path": str(top), "count": 3, "frequency": 1.0}],
                "cooccurrence": {top_key: []},
            }), encoding="utf-8")
            old_root = move_predictor.DEFAULT_SHARD_ROOT
            old_load_cooccur = move_predictor.load_cooccurrence
            try:
                move_predictor.DEFAULT_SHARD_ROOT = shard_root
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._PROJECT_SHARD_CACHE.clear()
                move_predictor._LOCAL_CACHE.clear()
                move_predictor.load_cooccurrence = lambda path=None: {
                    mid_key: [
                        {"partner": str(outside), "count": 4},
                        {"partner": str(partner), "count": 3},
                    ],
                }
                bundle = move_predictor.predict(
                    str(root), "study this repo", index_path=root / "missing.json",
                    use_current_structure=False,
                )
            finally:
                move_predictor.DEFAULT_SHARD_ROOT = old_root
                move_predictor.load_cooccurrence = old_load_cooccur
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._PROJECT_SHARD_CACHE.clear()
                move_predictor._LOCAL_CACHE.clear()

            paths = [m.payload.get("file_path") for m in bundle.moves if m.kind == "read"]
            self.assertIn(str(partner), paths)
            self.assertNotIn(str(outside), paths)

    def test_topic_shard_routes_matching_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "logic_router.py"
            target.write_text("x", encoding="utf-8")
            shard_root = root / "data" / "first_moves"
            (shard_root / "topics").mkdir(parents=True)
            (shard_root / "manifest.json").write_text(json.dumps({
                "version": 1,
                "projects": {},
                "topics": {"logic": {"path": "topics/logic.json"}},
            }), encoding="utf-8")
            (shard_root / "topics" / "logic.json").write_text(json.dumps({
                "version": 1,
                "topic": "logic",
                "top_reads": [{"path": str(target), "count": 3}],
            }), encoding="utf-8")
            old_root = move_predictor.DEFAULT_SHARD_ROOT
            try:
                move_predictor.DEFAULT_SHARD_ROOT = shard_root
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._TOPIC_SHARD_CACHE.clear()
                bundle = move_predictor.predict(
                    str(root), "study prolog logic routing",
                    index_path=root / "missing.json",
                    use_current_structure=False,
                )
            finally:
                move_predictor.DEFAULT_SHARD_ROOT = old_root
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._TOPIC_SHARD_CACHE.clear()

            paths = [m.payload.get("file_path") for m in bundle.moves if m.kind == "read"]
            self.assertIn(str(target), paths)
            self.assertIn("topic shards: 1 candidate(s)", bundle.notes)

    def test_topic_shard_filters_cross_project_reads(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as other_tmp:
            root = Path(tmp)
            target = root / "logic_router.py"
            outside = Path(other_tmp) / "logic_router.py"
            target.write_text("x", encoding="utf-8")
            outside.write_text("x", encoding="utf-8")
            shard_root = root / "data" / "first_moves"
            (shard_root / "topics").mkdir(parents=True)
            (shard_root / "manifest.json").write_text(json.dumps({
                "version": 1,
                "projects": {},
                "topics": {"logic": {"path": "topics/logic.json"}},
            }), encoding="utf-8")
            (shard_root / "topics" / "logic.json").write_text(json.dumps({
                "version": 1,
                "topic": "logic",
                "top_reads": [
                    {"path": str(outside), "count": 5},
                    {"path": str(target), "count": 3},
                ],
            }), encoding="utf-8")
            old_root = move_predictor.DEFAULT_SHARD_ROOT
            try:
                move_predictor.DEFAULT_SHARD_ROOT = shard_root
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._TOPIC_SHARD_CACHE.clear()
                bundle = move_predictor.predict(
                    str(root), "study logic routing",
                    index_path=root / "missing-index.json",
                    topic_shards="prefer",
                    use_current_structure=False,
                )
            finally:
                move_predictor.DEFAULT_SHARD_ROOT = old_root
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._TOPIC_SHARD_CACHE.clear()

            paths = [m.payload.get("file_path") for m in bundle.moves if m.kind == "read"]
            self.assertIn(str(target), paths)
            self.assertNotIn(str(outside), paths)

    def test_predict_resolves_relative_learned_reads_under_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source_dir = root / "src"
            source_dir.mkdir()
            project_top = source_dir / "project_top.py"
            topic = source_dir / "topic_hit.py"
            local = source_dir / "local_hit.py"
            neighbor = source_dir / "neighbor_hit.py"
            partner = source_dir / "partner_hit.py"
            parent = source_dir / "parent_hit.py"
            for path in (project_top, topic, local, neighbor, partner, parent):
                path.write_text("x", encoding="utf-8")
            (root / ".first_moves.json").write_text(json.dumps({
                "version": 1,
                "always_read": ["src/parent_hit.py"],
            }), encoding="utf-8")

            shard_root = root / "data" / "first_moves"
            project_shard = shard_root / "projects" / (
                move_predictor._project_shard_id(str(root)) + ".json"
            )
            project_shard.parent.mkdir(parents=True)
            (shard_root / "topics").mkdir(parents=True)
            project_key = os.path.normcase(os.path.normpath(str(root)))
            (shard_root / "manifest.json").write_text(json.dumps({
                "version": 1,
                "projects": {project_key: {"path": f"projects/{project_shard.name}"}},
                "topics": {"logic": {"path": "topics/logic.json"}},
            }), encoding="utf-8")
            project_shard.write_text(json.dumps({
                "version": 1,
                "project_root": project_key,
                "top_reads": [{"path": "src/project_top.py", "count": 3, "frequency": 1.0}],
            }), encoding="utf-8")
            (shard_root / "topics" / "logic.json").write_text(json.dumps({
                "version": 1,
                "topic": "logic",
                "top_reads": [{"path": "src/topic_hit.py", "count": 3}],
            }), encoding="utf-8")

            old_root = move_predictor.DEFAULT_SHARD_ROOT
            old_load_cooccur = move_predictor.load_cooccurrence
            old_recent = first_moves_db.recent_path_frequencies
            old_freshness = first_moves_db.local_history_freshness
            try:
                move_predictor.DEFAULT_SHARD_ROOT = shard_root
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._PROJECT_SHARD_CACHE.clear()
                move_predictor._TOPIC_SHARD_CACHE.clear()
                move_predictor._LOCAL_CACHE.clear()
                move_predictor.load_cooccurrence = lambda path=None: {
                    os.path.normcase(os.path.normpath(str(parent))): [
                        {"partner": "src/partner_hit.py", "count": 3},
                    ],
                }
                first_moves_db.recent_path_frequencies = lambda _root: {
                    "src/local_hit.py": 1.0,
                }
                first_moves_db.local_history_freshness = lambda _root: {
                    "local_history_fingerprint_matches": True,
                }
                bundle = move_predictor.predict(
                    str(root), "study logic routing",
                    index_path=root / "missing-index.json",
                    query_embedding=None,
                    topic_shards="prefer",
                    use_current_structure=False,
                )
            finally:
                move_predictor.DEFAULT_SHARD_ROOT = old_root
                move_predictor.load_cooccurrence = old_load_cooccur
                first_moves_db.recent_path_frequencies = old_recent
                first_moves_db.local_history_freshness = old_freshness
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._PROJECT_SHARD_CACHE.clear()
                move_predictor._TOPIC_SHARD_CACHE.clear()
                move_predictor._LOCAL_CACHE.clear()

            paths = {
                Path(m.payload.get("file_path", ""))
                for m in bundle.moves
                if m.kind == "read" and m.payload.get("file_path")
            }
            self.assertIn(project_top, paths)
            self.assertIn(topic, paths)
            self.assertIn(local, paths)
            self.assertIn(partner, paths)

    def test_logic_advice_live_bounded_uses_current_repo_candidates_without_overlay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            (root / "CLAUDE.md").write_text("x", encoding="utf-8")
            (root / "README.md").write_text("x", encoding="utf-8")
            (root / "pyproject.toml").write_text("x", encoding="utf-8")
            target = src / "logic_bridge.py"
            target.write_text("x", encoding="utf-8")

            old_swipl = os.environ.get("WIZARD_FIRST_MOVES_SWIPL")
            old_problog = os.environ.get("WIZARD_FIRST_MOVES_PROBLOG")
            try:
                os.environ["WIZARD_FIRST_MOVES_SWIPL"] = "0"
                os.environ["WIZARD_FIRST_MOVES_PROBLOG"] = "0"
                advice = move_predictor.logic_advice(
                    str(root),
                    "study logic bridge routing",
                    logic_mode="live_bounded",
                    min_score=0.5,
                    timeout_ms=1500,
                )
            finally:
                if old_swipl is None:
                    os.environ.pop("WIZARD_FIRST_MOVES_SWIPL", None)
                else:
                    os.environ["WIZARD_FIRST_MOVES_SWIPL"] = old_swipl
                if old_problog is None:
                    os.environ.pop("WIZARD_FIRST_MOVES_PROBLOG", None)
                else:
                    os.environ["WIZARD_FIRST_MOVES_PROBLOG"] = old_problog

            self.assertEqual(advice["status"], "ok")
            self.assertIn(advice["mode"], {"live_bounded", "live_relaxed", "auto"})
            self.assertEqual(advice["candidates"][0]["path"], str(target))
            self.assertIn("live", advice["candidates"][0]["source_layer"])

    def test_path_looks_like_test_surface_ignores_codex_temp_marker(self):
        temp_path = (
            "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\.codex-test-temp\\"
            "pytest-tempfiles\\src\\logic_bridge.py"
        )
        self.assertFalse(move_predictor._path_looks_like_test_surface(temp_path))
        self.assertTrue(move_predictor._path_looks_like_test_surface(r"C:\repo\tests\test_logic.py"))

    def test_live_logic_candidates_resolve_relative_learned_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "src" / "logic_bridge.py"
            outside = root.parent / f"{root.name}_outside_logic_bridge.py"
            target.parent.mkdir()
            target.write_text("x", encoding="utf-8")
            outside.write_text("x", encoding="utf-8")
            shard_root = root / "data" / "first_moves"
            project_shard = shard_root / "projects" / (
                move_predictor._project_shard_id(str(root)) + ".json"
            )
            project_shard.parent.mkdir(parents=True)
            (shard_root / "topics").mkdir(parents=True)
            project_key = os.path.normcase(os.path.normpath(str(root)))
            (shard_root / "manifest.json").write_text(json.dumps({
                "version": 1,
                "projects": {project_key: {"path": f"projects/{project_shard.name}"}},
                "topics": {"logic": {"path": "topics/logic.json"}},
            }), encoding="utf-8")
            project_shard.write_text(json.dumps({
                "version": 1,
                "project_root": project_key,
                "top_reads": [
                    {"path": "src/logic_bridge.py", "count": 3, "frequency": 1.0},
                    {"path": str(outside), "count": 3, "frequency": 1.0},
                ],
            }), encoding="utf-8")
            (shard_root / "topics" / "logic.json").write_text(json.dumps({
                "version": 1,
                "topic": "logic",
                "top_reads": [
                    {"path": "src/logic_bridge.py", "count": 3},
                    {"path": str(outside), "count": 5},
                ],
            }), encoding="utf-8")
            old_root = move_predictor.DEFAULT_SHARD_ROOT
            try:
                move_predictor.DEFAULT_SHARD_ROOT = shard_root
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._PROJECT_SHARD_CACHE.clear()
                move_predictor._TOPIC_SHARD_CACHE.clear()
                entries = move_predictor._live_logic_candidate_entries(
                    str(root),
                    "study logic bridge",
                )
            finally:
                move_predictor.DEFAULT_SHARD_ROOT = old_root
                move_predictor._SHARD_MANIFEST_CACHE = None
                move_predictor._PROJECT_SHARD_CACHE.clear()
                move_predictor._TOPIC_SHARD_CACHE.clear()
                try:
                    outside.unlink()
                except OSError:
                    pass

            paths = {entry["path"] for entry in entries}
            self.assertIn(str(target), paths)
            self.assertNotIn(str(outside), paths)

    def test_logic_advice_live_scores_first_moves_path_substrings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hook_dir = root / "src" / "mcp" / "hooks"
            hook_dir.mkdir(parents=True)
            (root / "CLAUDE.md").write_text("x", encoding="utf-8")
            (root / "README.md").write_text("x", encoding="utf-8")
            (root / "pyproject.toml").write_text("x", encoding="utf-8")
            target = hook_dir / "first_moves_hook.py"
            target.write_text("x", encoding="utf-8")

            old_swipl = os.environ.get("WIZARD_FIRST_MOVES_SWIPL")
            old_problog = os.environ.get("WIZARD_FIRST_MOVES_PROBLOG")
            try:
                os.environ["WIZARD_FIRST_MOVES_SWIPL"] = "0"
                os.environ["WIZARD_FIRST_MOVES_PROBLOG"] = "0"
                advice = move_predictor.logic_advice(
                    str(root),
                    "study first_moves hook logic",
                    logic_mode="live_bounded",
                    min_score=0.8,
                    timeout_ms=1000,
                )
            finally:
                if old_swipl is None:
                    os.environ.pop("WIZARD_FIRST_MOVES_SWIPL", None)
                else:
                    os.environ["WIZARD_FIRST_MOVES_SWIPL"] = old_swipl
                if old_problog is None:
                    os.environ.pop("WIZARD_FIRST_MOVES_PROBLOG", None)
                else:
                    os.environ["WIZARD_FIRST_MOVES_PROBLOG"] = old_problog

            self.assertEqual(advice["status"], "ok")
            self.assertEqual(advice["candidates"][0]["path"], str(target))
            self.assertIn("first_moves", advice["candidates"][0]["tags"])

    def test_logic_advice_live_bounded_skips_problog_on_small_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            (root / "CLAUDE.md").write_text("x", encoding="utf-8")
            (root / "README.md").write_text("x", encoding="utf-8")
            (root / "pyproject.toml").write_text("x", encoding="utf-8")
            target = src / "logic_bridge.py"
            target.write_text("x", encoding="utf-8")

            old_swipl = os.environ.get("WIZARD_FIRST_MOVES_SWIPL")
            old_problog = os.environ.get("WIZARD_FIRST_MOVES_PROBLOG")
            try:
                os.environ["WIZARD_FIRST_MOVES_SWIPL"] = "0"
                os.environ.pop("WIZARD_FIRST_MOVES_PROBLOG", None)
                advice = move_predictor.logic_advice(
                    str(root),
                    "study logic bridge routing",
                    logic_mode="live_bounded",
                    min_score=0.5,
                    timeout_ms=500,
                )
            finally:
                if old_swipl is None:
                    os.environ.pop("WIZARD_FIRST_MOVES_SWIPL", None)
                else:
                    os.environ["WIZARD_FIRST_MOVES_SWIPL"] = old_swipl
                if old_problog is None:
                    os.environ.pop("WIZARD_FIRST_MOVES_PROBLOG", None)
                else:
                    os.environ["WIZARD_FIRST_MOVES_PROBLOG"] = old_problog

            self.assertEqual(advice["status"], "ok")
            self.assertEqual(advice["candidates"][0]["path"], str(target))
            self.assertEqual(advice["live_status"]["problog"]["status"], "skipped_budget")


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
            self.assertIn("corpus_age_seconds", stats)
            self.assertIn("corpus_manifest_age_seconds", stats)
            self.assertIn("corpus_refresh_due", stats)
            self.assertIn("corpus_refresh_age_seconds", stats)
            self.assertIn("corpus_latest_source_mtime", stats)
            self.assertIn("logic_overlay_exists", stats)
            self.assertIn("logic_overlay_age_seconds", stats)
            self.assertIn("repo_fingerprint", stats)
            self.assertIn("stored_repo_fingerprint", stats)
            self.assertIn("local_history_fingerprint_matches", stats)
            self.assertIn("source_snapshot_age_seconds", stats)
            self.assertIn("local_hit_rate", stats)
            self.assertIn("logic_prefetch_observed", stats)
            self.assertIn("logic_prefetch_hit_rate", stats)
            self.assertIn("logic_prefetch_by_source", stats)
            self.assertIn("live_logic_prefetch_observed", stats)
            self.assertIn("live_logic_prefetch_hit_rate", stats)
            self.assertEqual(stats.get("zero_hit_observed_paths"), 3)

    def test_connect_normalizes_legacy_path_freq_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / first_moves_db.DB_FILENAME
            now = int(time.time())
            with sqlite3.connect(db) as conn:
                conn.executescript("""
                    CREATE TABLE prefetch_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        fired_at INTEGER NOT NULL,
                        session_id TEXT,
                        prompt_sha256 TEXT,
                        intent TEXT,
                        paths_json TEXT NOT NULL,
                        n_paths INTEGER NOT NULL,
                        confidence REAL
                    );
                    CREATE TABLE path_freq (
                        path TEXT PRIMARY KEY,
                        observed INTEGER NOT NULL,
                        hit_count INTEGER NOT NULL DEFAULT 0,
                        last_seen INTEGER NOT NULL,
                        last_hit_at INTEGER
                    );
                """)
                conn.execute(
                    "INSERT INTO path_freq(path, observed, hit_count, last_seen, last_hit_at) "
                    "VALUES(?,?,?,?,?)",
                    (r"C:\Repo\CLAUDE.md", 2, 1, now - 10, now - 9),
                )
                conn.execute(
                    "INSERT INTO path_freq(path, observed, hit_count, last_seen, last_hit_at) "
                    "VALUES(?,?,?,?,?)",
                    (r"c:/repo/claude.md", 3, 4, now, now),
                )

            conn = first_moves_db._connect(db)
            self.assertIsNotNone(conn)
            if conn is not None:
                conn.close()

            with sqlite3.connect(db) as conn:
                rows = conn.execute(
                    "SELECT path, observed, hit_count, last_seen, last_hit_at FROM path_freq"
                ).fetchall()
                self.assertEqual(len(rows), 1)
                path, observed, hit_count, last_seen, last_hit_at = rows[0]
                self.assertEqual(path, first_moves_db._norm(r"C:\Repo\CLAUDE.md"))
                self.assertEqual(observed, 5)
                self.assertEqual(hit_count, 5)
                self.assertEqual(last_seen, now)
                self.assertEqual(last_hit_at, now)
                self.assertIsNotNone(conn.execute(
                    "SELECT 1 FROM _first_moves_migration "
                    "WHERE name = 'norm_paths_2026_04_28'"
                ).fetchone())

    def test_no_db_when_no_root(self):
        self.assertEqual(first_moves_db.recent_path_frequencies(""), {})
        self.assertEqual(
            first_moves_db.local_history_freshness("").get("repo_fingerprint"),
            None,
        )
        self.assertFalse(first_moves_db.record_prefetch(
            project_root="", session_id="x", prompt_sha256="x",
            intent="x", paths=["a"], confidence=0.5,
        ))

    def test_recent_path_frequencies_skip_zero_hit_history_after_refactor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stale_path = str(root / "stale.py")
            self.assertTrue(first_moves_db.record_prefetch(
                project_root=str(root),
                session_id="s1",
                prompt_sha256="abc",
                intent="explore",
                paths=[stale_path],
                confidence=0.8,
            ))
            # Simulate a refactor after the local-history snapshot was stored.
            with sqlite3.connect(root / first_moves_db.DB_FILENAME) as conn:
                conn.execute(
                    "UPDATE first_moves_meta SET value = ? "
                    "WHERE key = 'repo_fingerprint'",
                    ("stale-fingerprint",),
                )

            stats = first_moves_db.stats(str(root))
            self.assertFalse(stats.get("local_history_fingerprint_matches"))
            self.assertEqual(first_moves_db.recent_path_frequencies(str(root)), {})

    def test_recent_path_frequencies_keep_hit_history_after_refactor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hit_path = str(root / "hit.py")
            self.assertTrue(first_moves_db.record_prefetch(
                project_root=str(root),
                session_id="s1",
                prompt_sha256="abc",
                intent="explore",
                paths=[hit_path],
                confidence=0.8,
            ))
            self.assertTrue(first_moves_db.record_hit(str(root), hit_path))
            with sqlite3.connect(root / first_moves_db.DB_FILENAME) as conn:
                conn.execute(
                    "UPDATE first_moves_meta SET value = ? "
                    "WHERE key = 'repo_fingerprint'",
                    ("stale-fingerprint",),
                )

            freq = first_moves_db.recent_path_frequencies(str(root))
            self.assertIn(first_moves_db._norm(hit_path), freq)

    def test_recent_path_frequencies_skip_zero_hit_logic_prefetches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logic_path = root / "logic_guess.py"
            plain_path = root / "plain_guess.py"
            for path in (logic_path, plain_path):
                path.write_text("x", encoding="utf-8")

            for i in range(5):
                self.assertTrue(first_moves_db.record_prefetch(
                    project_root=str(root),
                    session_id=f"logic-{i}",
                    prompt_sha256=f"logic-{i}",
                    intent="explore",
                    paths=[str(logic_path)],
                    confidence=0.8,
                    path_metadata={
                        str(logic_path): {
                            "source_layer": "live_swi",
                            "logic_mode": "auto",
                        },
                    },
                ))
            self.assertTrue(first_moves_db.record_prefetch(
                project_root=str(root),
                session_id="plain",
                prompt_sha256="plain",
                intent="explore",
                paths=[str(plain_path)],
                confidence=0.8,
            ))

            freq = first_moves_db.recent_path_frequencies(str(root))
            self.assertNotIn(first_moves_db._norm(str(logic_path)), freq)
            self.assertIn(first_moves_db._norm(str(plain_path)), freq)

    def test_recent_path_frequencies_keep_hit_logic_prefetches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logic_path = root / "logic_hit.py"
            logic_path.write_text("x", encoding="utf-8")
            self.assertTrue(first_moves_db.record_prefetch(
                project_root=str(root),
                session_id="logic",
                prompt_sha256="logic",
                intent="explore",
                paths=[str(logic_path)],
                confidence=0.8,
                path_metadata={
                    str(logic_path): {
                        "source_layer": "live_swi",
                        "logic_mode": "auto",
                    },
                },
            ))
            self.assertTrue(first_moves_db.record_hit(str(root), str(logic_path)))

            freq = first_moves_db.recent_path_frequencies(str(root))
            self.assertIn(first_moves_db._norm(str(logic_path)), freq)

    def test_stats_include_logic_overlay_freshness(self):
        with tempfile.TemporaryDirectory() as tmp:
            stats = first_moves_db.stats(tmp)
            self.assertIn("logic_overlay_path", stats)
            self.assertIn("logic_overlay_exists", stats)
            self.assertIn("logic_overlay_generated_at", stats)
            self.assertIn("logic_overlay_projects_written", stats)
            self.assertIn("logic_overlay_project_present", stats)
            self.assertIn("logic_overlay_project_path_priors", stats)
            self.assertIn("logic_overlay_project_head_fingerprint", stats)
            self.assertIn("logic_overlay_project_head_fingerprint_matches", stats)
            self.assertIn("logic_overlay_refresh_due", stats)
            self.assertIn("logic_overlay_refresh_reason", stats)
            self.assertIn("logic_overlay_refresh_status", stats)
            self.assertIn("logic_overlay_refresh_status_path", stats)
            self.assertIn("logic_overlay_refresh_status_age_seconds", stats)
            self.assertIn("logic_advice_calls", stats)
            self.assertIn("logic_advice_timeouts", stats)
            self.assertIn("logic_advice_accept_rate", stats)
            self.assertIn("logic_advice_live_calls", stats)
            self.assertIn("logic_advice_live_accept_rate", stats)
            self.assertIn("logic_prefetch_observed", stats)
            self.assertIn("logic_prefetch_hit_rate", stats)
            self.assertIn("logic_prefetch_by_source", stats)
            self.assertIn("live_logic_prefetch_observed", stats)
            self.assertIn("live_logic_prefetch_hit_rate", stats)

    def test_logic_prefetch_stats_credit_source_specific_hits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logic_path = root / "logic.py"
            cached_path = root / "cached.py"
            plain_path = root / "plain.py"
            self.assertTrue(first_moves_db.record_prefetch(
                project_root=str(root),
                session_id="logic-prefetch",
                prompt_sha256="abc",
                intent="explore",
                paths=[str(logic_path), str(cached_path), str(plain_path)],
                confidence=0.8,
                path_metadata={
                    str(logic_path): {
                        "source_layer": "live_swi",
                        "logic_mode": "auto",
                    },
                    str(cached_path): {
                        "source_layer": "cached_overlay",
                        "logic_mode": "cached",
                    },
                },
            ))

            before = first_moves_db.stats(str(root))
            self.assertEqual(before["logic_prefetch_observed"], 2)
            self.assertEqual(before["logic_prefetch_hits"], 0)
            self.assertEqual(before["logic_prefetch_hit_rate"], 0.0)
            self.assertEqual(
                before["logic_prefetch_by_source"]["live_swi"]["observed"], 1,
            )
            self.assertEqual(
                before["logic_prefetch_by_source"]["cached_overlay"]["observed"], 1,
            )
            self.assertEqual(before["live_logic_prefetch_observed"], 1)
            self.assertEqual(before["live_logic_prefetch_hits"], 0)
            self.assertEqual(before["live_logic_prefetch_hit_rate"], 0.0)

            self.assertTrue(first_moves_db.record_hit(str(root), str(logic_path)))
            self.assertTrue(first_moves_db.record_hit(str(root), str(cached_path)))
            self.assertTrue(first_moves_db.record_hit(str(root), str(plain_path)))
            after = first_moves_db.stats(str(root))
            self.assertEqual(after["total_hits"], 3)
            self.assertEqual(after["logic_prefetch_hits"], 2)
            self.assertEqual(after["logic_prefetch_hit_rate"], 1.0)
            self.assertEqual(after["logic_prefetch_by_source"]["live_swi"]["hits"], 1)
            self.assertEqual(after["logic_prefetch_by_source"]["live_swi"]["hit_rate"], 1.0)
            self.assertEqual(after["logic_prefetch_by_source"]["cached_overlay"]["hits"], 1)
            self.assertEqual(
                after["logic_prefetch_by_source"]["cached_overlay"]["hit_rate"], 1.0,
            )
            self.assertEqual(after["live_logic_prefetch_hits"], 1)
            self.assertEqual(after["live_logic_prefetch_hit_rate"], 1.0)

    def test_logic_prefetch_quality_can_limit_lookback_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            recent_path = root / "recent.py"
            old_path = root / "old.py"
            for path in (recent_path, old_path):
                path.write_text("x", encoding="utf-8")
            self.assertTrue(first_moves_db.record_prefetch(
                project_root=str(root),
                session_id="quality",
                prompt_sha256="quality",
                intent="explore",
                paths=[str(recent_path), str(old_path)],
                confidence=0.8,
                path_metadata={
                    str(recent_path): {
                        "source_layer": "live_swi",
                        "logic_mode": "auto",
                    },
                    str(old_path): {
                        "source_layer": "live_swi",
                        "logic_mode": "auto",
                    },
                },
            ))
            old_fired_at = int(time.time()) - 3 * 86400
            with sqlite3.connect(root / first_moves_db.DB_FILENAME) as conn:
                conn.execute(
                    "UPDATE prefetch_path_log SET fired_at = ? WHERE path = ?",
                    (old_fired_at, first_moves_db._norm(str(old_path))),
                )

            all_time = first_moves_db.logic_prefetch_quality(str(root))
            recent = first_moves_db.logic_prefetch_quality(str(root), days=1)

        self.assertIsNone(all_time["lookback_days"])
        self.assertEqual(all_time["live_logic_prefetch_observed"], 2)
        self.assertEqual(recent["lookback_days"], 1)
        self.assertEqual(recent["live_logic_prefetch_observed"], 1)
        self.assertEqual(recent["logic_prefetch_by_source"]["live_swi"]["observed"], 1)

    def test_missing_logic_overlay_reports_refresh_due(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing-overlay.json"
            fresh = first_moves_db._logic_overlay_freshness(tmp, logic_overlay_path=missing)

            self.assertFalse(fresh["logic_overlay_exists"])
            self.assertTrue(fresh["logic_overlay_refresh_due"])
            self.assertEqual(fresh["logic_overlay_refresh_reason"], "missing_overlay")
            self.assertEqual(
                fresh["logic_overlay_refresh_status_path"],
                str(missing.with_name("missing-overlay_refresh_status.json")),
            )

    def test_stats_include_logic_advice_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertTrue(first_moves_db.record_logic_advice(
                str(root),
                mode="live_bounded",
                status="timeout_partial",
                elapsed_ms=123,
                candidates=2,
                accepted=1,
                sources=["live_logic"],
            ))

            stats = first_moves_db.stats(str(root))

            self.assertEqual(stats["logic_advice_calls"], 1)
            self.assertEqual(stats["logic_advice_candidates"], 2)
            self.assertEqual(stats["logic_advice_accepted_candidates"], 1)
            self.assertEqual(stats["logic_advice_accept_rate"], 0.5)
            self.assertEqual(stats["logic_advice_timeouts"], 1)
            self.assertEqual(stats["logic_advice_live_calls"], 1)
            self.assertEqual(stats["logic_advice_live_candidates"], 2)
            self.assertEqual(stats["logic_advice_live_accepted_candidates"], 1)
            self.assertEqual(stats["logic_advice_live_accept_rate"], 0.5)
            self.assertEqual(stats["logic_advice_live_timeouts"], 1)
            self.assertGreaterEqual(stats["logic_advice_live_avg_elapsed_ms"], 123)
            self.assertEqual(stats["logic_advice_last_mode"], "live_bounded")
            self.assertEqual(stats["logic_advice_last_status"], "timeout_partial")
            self.assertGreaterEqual(stats["logic_advice_avg_elapsed_ms"], 123)

    def test_logic_advice_telemetry_can_mark_nested_live_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertTrue(first_moves_db.record_logic_advice(
                str(root),
                mode="live_bounded",
                status="ok",
                elapsed_ms=250,
                candidates=1,
                accepted=1,
                sources=["live_logic"],
                timeout=True,
            ))

            stats = first_moves_db.stats(str(root))

            self.assertEqual(stats["logic_advice_calls"], 1)
            self.assertEqual(stats["logic_advice_timeouts"], 1)
            self.assertEqual(stats["logic_advice_live_timeouts"], 1)
            self.assertEqual(stats["logic_advice_last_status"], "ok")

    def test_logic_advice_telemetry_separates_cached_and_live_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertTrue(first_moves_db.record_logic_advice(
                str(root),
                mode="cached",
                status="ok",
                elapsed_ms=20,
                candidates=2,
                accepted=2,
                sources=["cached_overlay"],
            ))
            self.assertTrue(first_moves_db.record_logic_advice(
                str(root),
                mode="auto",
                status="ok",
                elapsed_ms=200,
                candidates=3,
                accepted=1,
                sources=["cached_overlay", "live_logic"],
            ))

            stats = first_moves_db.stats(str(root))

        self.assertEqual(stats["logic_advice_calls"], 2)
        self.assertEqual(stats["logic_advice_candidates"], 5)
        self.assertEqual(stats["logic_advice_accepted_candidates"], 3)
        self.assertAlmostEqual(stats["logic_advice_accept_rate"], 0.6)
        self.assertEqual(stats["logic_advice_live_calls"], 1)
        self.assertEqual(stats["logic_advice_live_candidates"], 3)
        self.assertEqual(stats["logic_advice_live_accepted_candidates"], 1)
        self.assertAlmostEqual(stats["logic_advice_live_accept_rate"], 1 / 3)
        self.assertGreaterEqual(stats["logic_advice_live_avg_elapsed_ms"], 200)

    def test_corpus_freshness_reports_refresh_gate_separately(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "first_moves_corpus.manifest.json"
            now = int(time.time())
            manifest.write_text(json.dumps({
                "generated_at": now - 10 * 86400,
                "latest_source_mtime": now - 60,
                "transcripts_seen": 7,
                "accepted": 3,
                "accepted_by_agent": {"claude": 1, "codex": 2},
                "extract_cache_path": str(Path(tmp) / "cache.jsonl"),
                "extract_cache_hits": 5,
                "extract_cache_misses": 2,
                "shard_manifest_path": str(Path(tmp) / "first_moves" / "manifest.json"),
                "project_shards": 3,
                "topic_shards": 2,
            }), encoding="utf-8")
            os.utime(manifest, (now, now))
            original = first_moves_db.CORPUS_MANIFEST_PATH
            try:
                first_moves_db.CORPUS_MANIFEST_PATH = manifest
                fresh = first_moves_db._corpus_freshness()
            finally:
                first_moves_db.CORPUS_MANIFEST_PATH = original

            self.assertGreater(fresh["corpus_age_seconds"], 9 * 86400)
            self.assertLess(fresh["corpus_manifest_age_seconds"], 30)
            self.assertFalse(fresh["corpus_refresh_due"])
            self.assertEqual(fresh["corpus_transcripts_seen"], 7)
            self.assertEqual(fresh["corpus_accepted"], 3)
            self.assertEqual(fresh["corpus_accepted_by_agent"]["codex"], 2)
            self.assertEqual(fresh["corpus_extract_cache_hits"], 5)
            self.assertEqual(fresh["corpus_extract_cache_misses"], 2)
            self.assertAlmostEqual(fresh["corpus_extract_cache_hit_rate"], 5 / 7)
            self.assertEqual(fresh["first_moves_project_shards"], 3)
            self.assertEqual(fresh["first_moves_topic_shards"], 2)

    def test_corpus_freshness_reports_background_refresh_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            status = Path(tmp) / "first_moves_refresh_status.json"
            now = int(time.time())
            status.write_text(json.dumps({
                "updated_at": now - 5,
                "status": "failed",
                "stage": "embedding",
                "returncode": 7,
            }), encoding="utf-8")
            original = first_moves_db.CORPUS_REFRESH_STATUS_PATH
            try:
                first_moves_db.CORPUS_REFRESH_STATUS_PATH = status
                data = first_moves_db._corpus_refresh_status()
            finally:
                first_moves_db.CORPUS_REFRESH_STATUS_PATH = original

            self.assertEqual(data["corpus_refresh_status"], "failed")
            self.assertEqual(data["corpus_refresh_stage"], "embedding")
            self.assertEqual(data["corpus_refresh_returncode"], 7)
            self.assertLess(data["corpus_refresh_status_age_seconds"], 30)

    def test_logic_overlay_freshness_reports_background_refresh_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            status = Path(tmp) / "first_moves_logic_overlay_refresh_status.json"
            now = int(time.time())
            status.write_text(json.dumps({
                "updated_at": now - 5,
                "status": "failed",
                "stage": "logic_overlay",
                "returncode": 124,
                "reason": "timeout",
                "project_root": tmp,
            }), encoding="utf-8")
            original = first_moves_db.LOGIC_OVERLAY_REFRESH_STATUS_PATH
            try:
                first_moves_db.LOGIC_OVERLAY_REFRESH_STATUS_PATH = status
                data = first_moves_db._logic_overlay_refresh_status()
            finally:
                first_moves_db.LOGIC_OVERLAY_REFRESH_STATUS_PATH = original

            self.assertEqual(data["logic_overlay_refresh_status"], "failed")
            self.assertEqual(data["logic_overlay_refresh_stage"], "logic_overlay")
            self.assertEqual(data["logic_overlay_refresh_returncode"], 124)
            self.assertEqual(data["logic_overlay_refresh_status_reason"], "timeout")
            self.assertEqual(data["logic_overlay_refresh_status_project_root"], tmp)
            self.assertLess(data["logic_overlay_refresh_status_age_seconds"], 30)

    def test_stats_report_logic_overlay_project_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            overlay_path = root / "overlay.json"
            overlay_path.write_text(json.dumps({
                "version": 1,
                "generated_at": int(time.time()),
                "stats": {"projects_written": 1, "fresh_projects_added": 1},
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "repo_fingerprint": first_moves_db._repo_fingerprint(str(root)),
                        "path_priors": [
                            {"path": str(root / "a.py"), "score": 1.0},
                            {"path": str(root / "b.py"), "score": 0.9},
                        ],
                    },
                },
            }), encoding="utf-8")

            stats = first_moves_db.stats(tmp, logic_overlay_path=overlay_path)

            self.assertTrue(stats["logic_overlay_exists"])
            self.assertTrue(stats["logic_overlay_project_present"])
            self.assertEqual(stats["logic_overlay_project_path_priors"], 2)
            self.assertEqual(stats["logic_overlay_projects_written"], 1)
            self.assertTrue(stats["logic_overlay_project_fingerprint_matches"])
            self.assertFalse(stats["logic_overlay_refresh_due"])
            self.assertIsNone(stats["logic_overlay_refresh_reason"])

    def test_stats_rejects_suffix_only_logic_overlay_project_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            overlay_path = root / "overlay.json"
            target = root / "a.py"
            target.write_text("x", encoding="utf-8")
            project_key = os.path.normcase(os.path.normpath(str(root)))
            overlay_path.write_text(json.dumps({
                "version": 1,
                "generated_at": int(time.time()),
                "stats": {"projects_written": 1, "fresh_projects_added": 1},
                "projects": {
                    f"stale-{project_key}": {
                        "repo_fingerprint": first_moves_db._repo_fingerprint(str(root)),
                        "path_priors": [{"path": str(target), "score": 1.0}],
                    },
                },
            }), encoding="utf-8")

            stats = first_moves_db.stats(tmp, logic_overlay_path=overlay_path)

            self.assertFalse(stats["logic_overlay_project_present"])
            self.assertEqual(stats["logic_overlay_project_path_priors"], 0)
            self.assertTrue(stats["logic_overlay_refresh_due"])
            self.assertEqual(stats["logic_overlay_refresh_reason"], "project_missing")

    def test_stats_report_logic_overlay_fingerprint_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            overlay_path = root / "overlay.json"
            overlay_path.write_text(json.dumps({
                "version": 1,
                "generated_at": int(time.time()),
                "stats": {"projects_written": 1, "fresh_projects_added": 1},
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "repo_fingerprint": "stale-fingerprint",
                        "path_priors": [{"path": str(root / "a.py"), "score": 1.0}],
                    },
                },
            }), encoding="utf-8")

            stats = first_moves_db.stats(tmp, logic_overlay_path=overlay_path)

            self.assertTrue(stats["logic_overlay_project_present"])
            self.assertEqual(stats["logic_overlay_project_fingerprint"], "stale-fingerprint")
            self.assertFalse(stats["logic_overlay_project_fingerprint_matches"])
            self.assertTrue(stats["logic_overlay_refresh_due"])
            self.assertEqual(stats["logic_overlay_refresh_reason"], "repo_fingerprint_mismatch")

    def test_stats_refreshes_logic_overlay_when_dirty_fingerprint_differs(self):
        old_repo_fingerprint = first_moves_db._repo_fingerprint
        old_head_fingerprint = first_moves_db._repo_head_fingerprint
        try:
            first_moves_db._repo_fingerprint = lambda _root: "current-dirty"
            first_moves_db._repo_head_fingerprint = lambda _root: "same-head"
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                overlay_path = root / "overlay.json"
                overlay_path.write_text(json.dumps({
                    "version": 1,
                    "generated_at": int(time.time()),
                    "stats": {"projects_written": 1, "fresh_projects_added": 1},
                    "projects": {
                        os.path.normcase(os.path.normpath(str(root))): {
                            "repo_fingerprint": "old-dirty",
                            "repo_head_fingerprint": "same-head",
                            "path_priors": [{"path": str(root / "a.py"), "score": 1.0}],
                        },
                    },
                }), encoding="utf-8")

                stats = first_moves_db.stats(tmp, logic_overlay_path=overlay_path)
        finally:
            first_moves_db._repo_fingerprint = old_repo_fingerprint
            first_moves_db._repo_head_fingerprint = old_head_fingerprint

        self.assertTrue(stats["logic_overlay_project_present"])
        self.assertFalse(stats["logic_overlay_project_fingerprint_matches"])
        self.assertTrue(stats["logic_overlay_project_head_fingerprint_matches"])
        self.assertTrue(stats["logic_overlay_refresh_due"])
        self.assertEqual(stats["logic_overlay_refresh_reason"], "repo_fingerprint_mismatch")

    def test_stats_rejects_logic_overlay_when_only_head_fingerprint_mismatches(self):
        old_repo_fingerprint = first_moves_db._repo_fingerprint
        old_head_fingerprint = first_moves_db._repo_head_fingerprint
        try:
            first_moves_db._repo_fingerprint = lambda _root: None
            first_moves_db._repo_head_fingerprint = lambda _root: "current-head"
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                overlay_path = root / "overlay.json"
                overlay_path.write_text(json.dumps({
                    "version": 1,
                    "generated_at": int(time.time()),
                    "stats": {"projects_written": 1, "fresh_projects_added": 1},
                    "projects": {
                        os.path.normcase(os.path.normpath(str(root))): {
                            "repo_head_fingerprint": "old-head",
                            "path_priors": [{"path": str(root / "a.py"), "score": 1.0}],
                        },
                    },
                }), encoding="utf-8")

                stats = first_moves_db.stats(tmp, logic_overlay_path=overlay_path)
        finally:
            first_moves_db._repo_fingerprint = old_repo_fingerprint
            first_moves_db._repo_head_fingerprint = old_head_fingerprint

        self.assertTrue(stats["logic_overlay_project_present"])
        self.assertIsNone(stats["logic_overlay_project_fingerprint_matches"])
        self.assertFalse(stats["logic_overlay_project_head_fingerprint_matches"])
        self.assertTrue(stats["logic_overlay_refresh_due"])
        self.assertEqual(stats["logic_overlay_refresh_reason"], "repo_fingerprint_mismatch")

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
            env=self.env, timeout=60,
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
            capture_output=True, text=True, env=env, timeout=60,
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
        self.assertIn("whole-repo prediction", ctx)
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
        # In-process test (the subprocess variant blew through the 60s budget
        # because the lexical-grep + subsystem-routing layers walk the file
        # tree and that layered with subprocess startup is too much for one
        # test). Drives _maybe_predict_secondary_repo directly.
        sys.path.insert(0, str(_HOOKS))
        import first_moves_hook as fmh  # type: ignore
        # docs/wizard sibling of the test's project root.
        sub = self.project / "docs" / "wizard"
        sub.mkdir(parents=True)
        (sub / "README.md").write_text("sub readme", encoding="utf-8")
        prompt = "explore docs/wizard for ideas to wire into the main system"
        result = fmh._maybe_predict_secondary_repo(prompt, str(self.project))
        self.assertIsNotNone(result, "secondary should fire for relative subdir")
        ctx = result["hookSpecificOutput"]["additionalContext"]
        self.assertIn("docs", ctx)

    def test_secondary_predict_fires_on_explore_without_path(self):
        # In-process. Bare exploratory verb + no path ⇒ falls back to
        # session_cwd, predictor runs there, secondary fires.
        sys.path.insert(0, str(_HOOKS))
        import first_moves_hook as fmh  # type: ignore
        result = fmh._maybe_predict_secondary_repo(
            "now explore the repo more deeply", str(self.project),
        )
        self.assertIsNotNone(result,
            "secondary should fall back to session cwd on bare explore intent")
        ctx = result["hookSpecificOutput"]["additionalContext"]
        self.assertIn("whole-repo prediction", ctx)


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
            capture_output=True, text=True, env=self.env, timeout=60,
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
            capture_output=True, text=True, env=env, timeout=60,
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

    def test_predict_resolves_relative_neighbor_file_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "src" / "neighbor_only.txt"
            target.parent.mkdir()
            target.write_text("nb", encoding="utf-8")
            self._seed_index([
                {"_vec": [1.0, 0.0],
                 "session_id": "match",
                 "project_root": tmp,
                 "tool_calls": [
                     {"name": "Read", "input": {"file_path": "src/neighbor_only.txt"}}
                 ],
                 "intent_text_head": "matching prompt"},
            ])
            move_predictor._LOCAL_CACHE.clear()
            bundle = move_predictor.predict(
                tmp, "anything",
                query_embedding=self.np.array([1.0, 0.0], dtype=self.np.float32),
            )

            paths = [m.payload.get("file_path") for m in bundle.moves
                     if m.kind == "read" and m.payload.get("file_path")]
            self.assertIn(str(target), paths)

    def test_predict_filters_cross_project_neighbor_file_reads(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as other_tmp:
            target = Path(tmp) / "neighbor_only.txt"
            outside = Path(other_tmp) / "outside_neighbor.txt"
            target.write_text("nb", encoding="utf-8")
            outside.write_text("nb", encoding="utf-8")
            self._seed_index([
                {"_vec": [1.0, 0.0],
                 "session_id": "outside",
                 "project_root": other_tmp,
                 "tool_calls": [
                     {"name": "Read", "input": {"file_path": str(outside)}}
                 ],
                 "intent_text_head": "matching prompt"},
                {"_vec": [0.9, 0.1],
                 "session_id": "inside",
                 "project_root": tmp,
                 "tool_calls": [
                     {"name": "Read", "input": {"file_path": str(target)}}
                 ],
                 "intent_text_head": "matching prompt"},
            ])
            move_predictor._LOCAL_CACHE.clear()
            bundle = move_predictor.predict(
                tmp, "anything",
                query_embedding=self.np.array([1.0, 0.0], dtype=self.np.float32),
            )

            paths = [m.payload.get("file_path") for m in bundle.moves
                     if m.kind == "read" and m.payload.get("file_path")]
            self.assertIn(str(target), paths)
            self.assertNotIn(str(outside), paths)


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

    def test_corpus_miner_reuses_incremental_extract_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            projects = root / "projects"
            out_dir = root / "out"
            projects.mkdir()
            transcript = projects / "session.jsonl"
            transcript.write_text("\n".join([
                json.dumps({
                    "type": "user",
                    "message": {"role": "user", "content": "fix the build"},
                    "cwd": str(root),
                    "sessionId": "cache-test",
                    "timestamp": "2026-04-28T00:00:00Z",
                }),
                json.dumps({
                    "type": "assistant",
                    "message": {"role": "assistant", "content": [
                        {"type": "tool_use", "name": "Read", "input": {"file_path": "main.py"}},
                    ]},
                }),
            ]) + "\n", encoding="utf-8")
            sys.path.insert(0, str(_SCRIPTS))
            import build_first_moves_corpus as mine  # type: ignore

            rc = mine.main([
                "--projects-dir", str(projects),
                "--out-dir", str(out_dir),
                "--no-codex",
                "--quiet",
            ])
            self.assertEqual(rc, 0)
            first_manifest = json.loads(
                (out_dir / "first_moves_corpus.manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(first_manifest["extract_cache_hits"], 0)
            self.assertEqual(first_manifest["extract_cache_misses"], 1)

            original = mine._extract_session
            try:
                def fail_extract(_path):
                    raise AssertionError("unchanged transcript should come from cache")

                mine._extract_session = fail_extract
                rc = mine.main([
                    "--projects-dir", str(projects),
                    "--out-dir", str(out_dir),
                    "--no-codex",
                    "--quiet",
                ])
            finally:
                mine._extract_session = original

            self.assertEqual(rc, 0)
            second_manifest = json.loads(
                (out_dir / "first_moves_corpus.manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(second_manifest["extract_cache_hits"], 1)
            self.assertEqual(second_manifest["extract_cache_misses"], 0)
            corpus_lines = (out_dir / "first_moves_corpus.jsonl").read_text(
                encoding="utf-8"
            ).splitlines()
            self.assertEqual(len(corpus_lines), 1)

    def test_corpus_miner_reparses_changed_transcript(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            projects = root / "projects"
            out_dir = root / "out"
            projects.mkdir()
            transcript = projects / "session.jsonl"

            def write_transcript(prompt: str, file_path: str) -> None:
                transcript.write_text("\n".join([
                    json.dumps({
                        "type": "user",
                        "message": {"role": "user", "content": prompt},
                        "cwd": str(root),
                        "sessionId": "cache-test",
                        "timestamp": "2026-04-28T00:00:00Z",
                    }),
                    json.dumps({
                        "type": "assistant",
                        "message": {"role": "assistant", "content": [
                            {"type": "tool_use", "name": "Read", "input": {"file_path": file_path}},
                        ]},
                    }),
                ]) + "\n", encoding="utf-8")

            write_transcript("fix the build", "main.py")
            sys.path.insert(0, str(_SCRIPTS))
            import build_first_moves_corpus as mine  # type: ignore

            rc = mine.main([
                "--projects-dir", str(projects),
                "--out-dir", str(out_dir),
                "--no-codex",
                "--quiet",
            ])
            self.assertEqual(rc, 0)
            time.sleep(1.1)  # ensure mtime changes on coarse filesystems
            write_transcript("fix the parser", "parser.py")

            rc = mine.main([
                "--projects-dir", str(projects),
                "--out-dir", str(out_dir),
                "--no-codex",
                "--quiet",
            ])
            self.assertEqual(rc, 0)

            manifest = json.loads(
                (out_dir / "first_moves_corpus.manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["extract_cache_hits"], 0)
            self.assertEqual(manifest["extract_cache_misses"], 1)
            corpus = [
                json.loads(line)
                for line in (out_dir / "first_moves_corpus.jsonl").read_text(
                    encoding="utf-8"
                ).splitlines()
            ]
            self.assertEqual(corpus[0]["first_user_text"], "fix the parser")
            self.assertEqual(corpus[0]["tool_calls"][0]["input"]["file_path"], "parser.py")

    def test_corpus_miner_writes_project_and_topic_shards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            projects = root / "projects"
            out_dir = root / "out"
            projects.mkdir()
            transcript = projects / "session.jsonl"
            transcript.write_text("\n".join([
                json.dumps({
                    "type": "user",
                    "message": {"role": "user", "content": "study prolog logic cache"},
                    "cwd": str(root),
                    "sessionId": "shard-test",
                    "timestamp": "2026-04-28T00:00:00Z",
                }),
                json.dumps({
                    "type": "assistant",
                    "message": {"role": "assistant", "content": [
                        {"type": "tool_use", "name": "Read", "input": {"file_path": str(root / "logic.py")}},
                    ]},
                }),
            ]) + "\n", encoding="utf-8")
            sys.path.insert(0, str(_SCRIPTS))
            import build_first_moves_corpus as mine  # type: ignore

            rc = mine.main([
                "--projects-dir", str(projects),
                "--out-dir", str(out_dir),
                "--no-codex",
                "--quiet",
            ])
            self.assertEqual(rc, 0)
            manifest = json.loads((out_dir / "first_moves" / "manifest.json").read_text(encoding="utf-8"))
            project_key = os.path.normcase(os.path.normpath(str(root)))
            self.assertIn(project_key, manifest["projects"])
            self.assertIn("logic", manifest["topics"])
            project_shard = json.loads(
                (out_dir / "first_moves" / manifest["projects"][project_key]["path"]).read_text(encoding="utf-8")
            )
            self.assertEqual(project_shard["top_reads"][0]["path"], os.path.normcase(os.path.normpath(str(root / "logic.py"))))


class SessionStartFirstMovesRefreshTests(unittest.TestCase):
    def test_corpus_refresh_age_seconds_honors_env_override(self):
        old = os.environ.get("WIZARD_FIRST_MOVES_REFRESH_AGE_SECONDS")
        try:
            os.environ["WIZARD_FIRST_MOVES_REFRESH_AGE_SECONDS"] = "900"
            self.assertEqual(session_start_hook._corpus_refresh_age_seconds(), 900)
            os.environ["WIZARD_FIRST_MOVES_REFRESH_AGE_SECONDS"] = "-5"
            self.assertEqual(session_start_hook._corpus_refresh_age_seconds(), 0)
            os.environ["WIZARD_FIRST_MOVES_REFRESH_AGE_SECONDS"] = "not-an-int"
            self.assertEqual(
                session_start_hook._corpus_refresh_age_seconds(),
                session_start_hook.CORPUS_REFRESH_AGE_SECONDS,
            )
        finally:
            if old is None:
                os.environ.pop("WIZARD_FIRST_MOVES_REFRESH_AGE_SECONDS", None)
            else:
                os.environ["WIZARD_FIRST_MOVES_REFRESH_AGE_SECONDS"] = old

    def test_logic_overlay_refresh_timeout_helpers_honor_env_override(self):
        old_process = os.environ.get("WIZARD_FIRST_MOVES_LOGIC_REFRESH_TIMEOUT_SECONDS")
        old_swi = os.environ.get("WIZARD_FIRST_MOVES_LOGIC_REFRESH_SWI_TIMEOUT_SECONDS")
        old_problog = os.environ.get("WIZARD_FIRST_MOVES_LOGIC_REFRESH_PROBLOG_TIMEOUT_SECONDS")
        try:
            os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_TIMEOUT_SECONDS"] = "1800"
            os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_SWI_TIMEOUT_SECONDS"] = "45"
            os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_PROBLOG_TIMEOUT_SECONDS"] = "25"
            self.assertEqual(session_start_hook._logic_overlay_refresh_timeout_seconds(), 1800)
            self.assertEqual(session_start_hook._logic_overlay_refresh_swi_timeout_seconds(), 45)
            self.assertEqual(session_start_hook._logic_overlay_refresh_problog_timeout_seconds(), 25)
            os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_TIMEOUT_SECONDS"] = "-3"
            os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_SWI_TIMEOUT_SECONDS"] = "0"
            os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_PROBLOG_TIMEOUT_SECONDS"] = "bad"
            self.assertEqual(session_start_hook._logic_overlay_refresh_timeout_seconds(), 1)
            self.assertEqual(session_start_hook._logic_overlay_refresh_swi_timeout_seconds(), 1)
            self.assertEqual(session_start_hook._logic_overlay_refresh_problog_timeout_seconds(), 15)
        finally:
            if old_process is None:
                os.environ.pop("WIZARD_FIRST_MOVES_LOGIC_REFRESH_TIMEOUT_SECONDS", None)
            else:
                os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_TIMEOUT_SECONDS"] = old_process
            if old_swi is None:
                os.environ.pop("WIZARD_FIRST_MOVES_LOGIC_REFRESH_SWI_TIMEOUT_SECONDS", None)
            else:
                os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_SWI_TIMEOUT_SECONDS"] = old_swi
            if old_problog is None:
                os.environ.pop("WIZARD_FIRST_MOVES_LOGIC_REFRESH_PROBLOG_TIMEOUT_SECONDS", None)
            else:
                os.environ["WIZARD_FIRST_MOVES_LOGIC_REFRESH_PROBLOG_TIMEOUT_SECONDS"] = old_problog

    def test_refresh_child_chain_is_valid_python(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            miner = root / "mine.py"
            indexer = root / "index.py"
            miner.write_text("raise SystemExit(0)\n", encoding="utf-8")
            indexer.write_text("raise SystemExit(0)\n", encoding="utf-8")
            chain = session_start_hook._first_moves_refresh_chain(
                root / "first_moves_refresh.lock",
                root / "first_moves_refresh_status.json",
                miner,
                indexer,
            )

            compile(chain, "<first_moves_refresh_chain>", "exec")
            self.assertIn("stage': 'embedding'", chain)

    def test_refresh_child_chain_handles_missing_indexer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            miner = root / "mine.py"
            miner.write_text("raise SystemExit(0)\n", encoding="utf-8")
            chain = session_start_hook._first_moves_refresh_chain(
                root / "first_moves_refresh.lock",
                root / "first_moves_refresh_status.json",
                miner,
                root / "missing_index.py",
            )

            compile(chain, "<first_moves_refresh_chain>", "exec")
            self.assertIn("rc2 = 0", chain)

    def test_logic_overlay_refresh_child_chain_is_valid_python(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            builder = root / "build_logic_overlay.py"
            builder.write_text("raise SystemExit(0)\n", encoding="utf-8")
            chain = session_start_hook._first_moves_logic_overlay_refresh_chain(
                root / "first_moves_logic_overlay_refresh.lock",
                root / "first_moves_logic_overlay_refresh_status.json",
                builder,
                root / "project",
                root / "first_moves_logic_overlay.json",
                process_timeout_seconds=1800,
                swi_timeout_seconds=45,
                problog_timeout_seconds=25,
            )

            compile(chain, "<first_moves_logic_overlay_refresh_chain>", "exec")
            self.assertIn("'stage': 'logic_overlay'", chain)
            self.assertIn("--project-root", chain)
            self.assertIn("--swi-timeout-seconds", chain)
            self.assertIn("'45'", chain)
            self.assertIn("--problog-timeout-seconds", chain)
            self.assertIn("'25'", chain)
            self.assertIn("timeout=1800", chain)

    def test_logic_overlay_refresh_skips_when_freshness_not_due(self):
        old_freshness = first_moves_db._logic_overlay_freshness
        old_acquire = session_start_hook._acquire_first_moves_refresh_lock
        try:
            seen = {}

            def fake_freshness(project_root, *, logic_overlay_path=None):
                seen["project_root"] = project_root
                seen["logic_overlay_path"] = str(logic_overlay_path)
                return {
                    "logic_overlay_refresh_due": False,
                    "logic_overlay_refresh_reason": None,
                }

            def fail_acquire(_path):
                raise AssertionError("refresh lock should not be acquired")

            first_moves_db._logic_overlay_freshness = fake_freshness
            session_start_hook._acquire_first_moves_refresh_lock = fail_acquire

            with tempfile.TemporaryDirectory() as tmp:
                project = Path(tmp)
                session_start_hook._maybe_refresh_first_moves_logic_overlay(str(project))
        finally:
            first_moves_db._logic_overlay_freshness = old_freshness
            session_start_hook._acquire_first_moves_refresh_lock = old_acquire

        self.assertEqual(seen["project_root"], str(project))
        self.assertTrue(seen["logic_overlay_path"].endswith("first_moves_logic_overlay.json"))

    def test_refresh_lock_blocks_overlapping_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "first_moves_refresh.lock"
            fd = session_start_hook._acquire_first_moves_refresh_lock(lock_path)
            self.assertIsNotNone(fd)
            if fd is not None:
                os.close(fd)

            self.assertIsNone(
                session_start_hook._acquire_first_moves_refresh_lock(lock_path)
            )

    def test_refresh_lock_reclaims_stale_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "first_moves_refresh.lock"
            lock_path.write_text("old", encoding="utf-8")
            old = int(time.time()) - session_start_hook.CORPUS_REFRESH_LOCK_SECONDS - 10
            os.utime(lock_path, (old, old))

            fd = session_start_hook._acquire_first_moves_refresh_lock(lock_path)
            self.assertIsNotNone(fd)
            if fd is not None:
                os.close(fd)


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

    def test_hit_tracker_hook_credits_logic_source_hit(self):
        logic_path = self.project / "b.txt"
        first_moves_db.record_prefetch(
            project_root=str(self.project),
            session_id="logic-hit-test",
            prompt_sha256="logic",
            intent="explore",
            paths=[str(logic_path)],
            confidence=0.9,
            path_metadata={
                str(logic_path): {
                    "source_layer": "live_swi",
                    "logic_mode": "auto",
                },
            },
        )
        env = os.environ.copy()
        env["WIZARD_FIRST_MOVES"] = "1"
        env["WIZARD_TOOL_CACHE_DIR"] = self.tmpdir
        proc = subprocess.run(
            [sys.executable, str(_HOOKS / "first_moves_hit_tracker_hook.py")],
            input=json.dumps({
                "tool_name": "Read",
                "tool_input": {"file_path": str(logic_path)},
                "tool_response": {"content": "anything"},
                "cwd": str(self.project),
            }),
            capture_output=True, text=True, env=env, timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        stats = first_moves_db.stats(str(self.project))
        self.assertEqual(stats["total_hits"], 1)
        self.assertEqual(stats["logic_prefetch_hits"], 1)
        self.assertEqual(stats["logic_prefetch_hit_rate"], 1.0)
        self.assertEqual(stats["logic_prefetch_by_source"]["live_swi"]["hits"], 1)
        self.assertEqual(stats["live_logic_prefetch_hits"], 1)
        self.assertEqual(stats["live_logic_prefetch_hit_rate"], 1.0)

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

    def test_first_moves_hook_live_logic_disabled_by_default(self):
        env = os.environ.copy()
        env["WIZARD_TOOL_CACHE_DIR"] = self.tmpdir
        env.pop("WIZARD_FIRST_MOVES_LIVE_LOGIC", None)
        proc = subprocess.run(
            [sys.executable, str(_HOOKS / "first_moves_hook.py")],
            input=json.dumps({
                "session_id": "live-logic-off",
                "cwd": str(self.project),
                "prompt": "study logic bridge",
            }),
            capture_output=True, text=True, env=env, timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("live logic advice", proc.stdout)

    def test_first_moves_hook_live_logic_enabled_prefetches_overlay_candidate(self):
        (self.project / "CLAUDE.md").write_text("x", encoding="utf-8")
        target = self.project / "overlay_only.py"
        target.write_text("x", encoding="utf-8")
        overlay_path = self.project / "overlay.json"
        overlay_path.write_text(json.dumps({
            "version": 1,
            "projects": {
                os.path.normcase(os.path.normpath(str(self.project))): {
                    "path_priors": [{
                        "path": str(target),
                        "score": 0.95,
                        "tags": ["logic", "bridge"],
                        "reason": "hook live logic overlay test",
                    }],
                },
            },
        }), encoding="utf-8")
        env = os.environ.copy()
        env["WIZARD_TOOL_CACHE_DIR"] = self.tmpdir
        env["WIZARD_FIRST_MOVES"] = "1"
        env["WIZARD_FIRST_MOVES_LIVE_LOGIC"] = "cached"
        env["WIZARD_FIRST_MOVES_LOGIC_OVERLAY"] = str(overlay_path)
        proc = subprocess.run(
            [sys.executable, str(_HOOKS / "first_moves_hook.py")],
            input=json.dumps({
                "session_id": f"live-logic-on-{time.time_ns()}",
                "cwd": str(self.project),
                "prompt": "study logic bridge",
            }),
            capture_output=True, text=True, env=env, timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("live logic advice: ok mode=cached (1 accepted)", proc.stdout)
        self.assertIn(target.name, proc.stdout)
        stats = first_moves_db.stats(str(self.project))
        self.assertGreaterEqual(stats["logic_prefetch_observed"], 1)
        self.assertEqual(stats["live_logic_prefetch_observed"], 0)
        self.assertEqual(stats["logic_prefetch_hits"], 0)
        self.assertIn("cached_overlay", stats["logic_prefetch_by_source"])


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

    def test_first_moves_predict_uses_logic_overlay_by_default_and_can_opt_out(self):
        tool_schema = self.tools["first_moves_predict"]
        self.assertIn("use_logic_overlay", tool_schema["inputSchema"]["properties"])
        self.assertIn("logic_mode", tool_schema["inputSchema"]["properties"])
        self.assertIn("logic_timeout_ms", tool_schema["inputSchema"]["properties"])
        self.assertIn("topic_shards", tool_schema["inputSchema"]["properties"])
        props = tool_schema["inputSchema"]["properties"]
        self.assertIs(props["use_embedding"]["default"], True)
        self.assertIs(props["use_logic_overlay"]["default"], True)
        self.assertEqual(props["logic_mode"]["default"], "auto")
        self.assertEqual(props["logic_timeout_ms"]["default"], 1500)
        self.assertEqual(props["topic_shards"]["default"], "auto")
        self.assertIn("auto", props["logic_mode"]["enum"])
        self.assertIn("prefer", props["topic_shards"]["enum"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "CLAUDE.md").write_text("p", encoding="utf-8")
            target = root / "src" / "hidden_candidate.py"
            target.parent.mkdir()
            target.write_text("x", encoding="utf-8")
            overlay_path = root / "overlay.json"
            overlay_path.write_text(json.dumps({
                "version": 1,
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "path_priors": [{
                            "path": str(target),
                            "score": 1.0,
                            "tags": ["logic", "overlay", "target"],
                            "reason": "offline logic overlay test",
                        }],
                    },
                },
            }), encoding="utf-8")

            defaulted = self.wms.tool_first_moves_predict({
                "project_root": str(root),
                "prompt": "study logic overlay target",
                "use_embedding": False,
                "logic_overlay_path": str(overlay_path),
            })
            opted_out = self.wms.tool_first_moves_predict({
                "project_root": str(root),
                "prompt": "study logic overlay target",
                "use_embedding": False,
                "logic_overlay_path": str(overlay_path),
                "use_logic_overlay": False,
                "logic_overlay_min_score": 0.85,
            })

        defaulted_paths = {
            move.get("payload", {}).get("file_path")
            for move in defaulted["moves"]
            if move.get("kind") == "read"
        }
        opted_out_paths = {
            move.get("payload", {}).get("file_path")
            for move in opted_out["moves"]
            if move.get("kind") == "read"
        }
        self.assertIn(str(target), defaulted_paths)
        self.assertNotIn(str(target), opted_out_paths)
        self.assertTrue(any(
            "logic auto" in str(note)
            for note in defaulted.get("notes", [])
        ))

    def test_first_moves_stats_handles_missing_db(self):
        self.assertIn("first_moves_stats", self.tools)
        tool_schema = self.tools["first_moves_stats"]
        self.assertIn("logic_overlay_path", tool_schema["inputSchema"]["properties"])
        with tempfile.TemporaryDirectory() as tmp:
            res = self.wms.tool_first_moves_stats({"project_root": tmp})
        # Project has no DB yet, but freshness fields are still useful.
        self.assertEqual(res["project_root"], tmp)
        self.assertNotIn("total_fires", res)
        self.assertIn("corpus_age_seconds", res)
        self.assertIn("corpus_manifest_age_seconds", res)
        self.assertIn("corpus_refresh_due", res)
        self.assertIn("corpus_refresh_status", res)
        self.assertIn("corpus_refresh_status_path", res)
        self.assertIn("corpus_refresh_status_age_seconds", res)
        self.assertIn("corpus_extract_cache_hits", res)
        self.assertIn("corpus_extract_cache_misses", res)
        self.assertIn("corpus_extract_cache_hit_rate", res)
        self.assertIn("first_moves_project_shards", res)
        self.assertIn("first_moves_topic_shards", res)
        self.assertIn("logic_overlay_exists", res)
        self.assertIn("logic_overlay_age_seconds", res)
        self.assertIn("logic_overlay_project_head_fingerprint", res)
        self.assertIn("logic_overlay_project_head_fingerprint_matches", res)
        self.assertIn("logic_overlay_refresh_status", res)
        self.assertIn("logic_overlay_refresh_status_path", res)
        self.assertIn("logic_overlay_refresh_status_age_seconds", res)
        self.assertIn("logic_advice_accept_rate", res)
        self.assertIn("logic_advice_live_calls", res)
        self.assertIn("logic_advice_live_accept_rate", res)
        self.assertIn("logic_prefetch_observed", res)
        self.assertIn("logic_prefetch_hit_rate", res)
        self.assertIn("logic_prefetch_by_source", res)
        self.assertIn("live_logic_prefetch_observed", res)
        self.assertIn("live_logic_prefetch_hit_rate", res)
        self.assertIn("repo_fingerprint", res)
        self.assertIn(
            "logic_prefetch_by_source",
            tool_schema.get("description", ""),
        )

    def test_codex_binary_first_moves_schema_matches_python_wrapper_fields(self):
        binary = _REPO / "build" / "wizard_erasmus.exe"
        if not binary.exists():
            self.skipTest("wizard_erasmus binary is not built")
        proc = subprocess.run(
            [str(binary), "--list-tools", "--tool-profile", "codex"],
            cwd=_REPO,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        binary_tools = {tool["name"]: tool for tool in payload.get("tools", [])}

        expected_fields = {
            "first_moves_predict": {
                "project_root", "prompt", "use_embedding", "use_logic_overlay",
                "logic_overlay_path", "logic_mode", "logic_timeout_ms",
                "topic_shards", "logic_overlay_min_score",
                "logic_overlay_max_additions",
            },
            "first_moves_logic_advice": {
                "project_root", "prompt", "existing_read_paths",
                "logic_overlay_path", "logic_mode", "max_additions",
                "min_score", "timeout_ms",
            },
            "first_moves_stats": {"project_root", "logic_overlay_path"},
        }
        for name, fields in expected_fields.items():
            self.assertIn(name, self.tools)
            self.assertIn(name, binary_tools)
            python_props = self.tools[name]["inputSchema"]["properties"]
            binary_props = binary_tools[name]["input_schema"]["properties"]
            self.assertTrue(fields <= set(python_props), name)
            self.assertTrue(fields <= set(binary_props), name)

    def test_first_moves_stats_accepts_logic_overlay_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            overlay_path = root / "overlay.json"
            overlay = {
                "version": 1,
                "generated_at": int(time.time()),
                "stats": {"projects_written": 1, "fresh_projects_added": 1},
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "repo_fingerprint": "",
                        "path_priors": [{"path": str(root / "a.py"), "score": 1.0}],
                    },
                },
            }
            overlay_path.write_text(json.dumps(overlay), encoding="utf-8")
            root_key = os.path.normcase(os.path.normpath(str(root)))
            overlay["projects"][root_key]["repo_fingerprint"] = (
                first_moves_db._repo_fingerprint(str(root)) or ""
            )
            overlay_path.write_text(json.dumps(overlay), encoding="utf-8")

            res = self.wms.tool_first_moves_stats({
                "project_root": str(root),
                "logic_overlay_path": str(overlay_path),
            })

        self.assertEqual(res["logic_overlay_path"], str(overlay_path))
        self.assertEqual(
            res["logic_overlay_refresh_status_path"],
            str(overlay_path.with_name("overlay_refresh_status.json")),
        )
        self.assertTrue(res["logic_overlay_project_present"])
        self.assertEqual(res["logic_overlay_project_path_priors"], 1)
        self.assertTrue(res["logic_overlay_project_fingerprint_matches"])
        self.assertIn("logic_overlay_project_head_fingerprint_matches", res)

    def test_first_moves_stats_reports_dirty_fingerprint_mismatch_as_stale(self):
        old_repo_fingerprint = first_moves_db._repo_fingerprint
        old_head_fingerprint = first_moves_db._repo_head_fingerprint
        try:
            first_moves_db._repo_fingerprint = lambda _root: "current-dirty"
            first_moves_db._repo_head_fingerprint = lambda _root: "same-head"
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                overlay_path = root / "overlay.json"
                overlay_path.write_text(json.dumps({
                    "version": 1,
                    "generated_at": int(time.time()),
                    "stats": {"projects_written": 1, "fresh_projects_added": 1},
                    "projects": {
                        os.path.normcase(os.path.normpath(str(root))): {
                            "repo_fingerprint": "old-dirty",
                            "repo_head_fingerprint": "same-head",
                            "path_priors": [{"path": str(root / "a.py"), "score": 1.0}],
                        },
                    },
                }), encoding="utf-8")

                res = self.wms.tool_first_moves_stats({
                    "project_root": str(root),
                    "logic_overlay_path": str(overlay_path),
                })
        finally:
            first_moves_db._repo_fingerprint = old_repo_fingerprint
            first_moves_db._repo_head_fingerprint = old_head_fingerprint

        self.assertFalse(res["logic_overlay_project_fingerprint_matches"])
        self.assertTrue(res["logic_overlay_project_head_fingerprint_matches"])
        self.assertTrue(res["logic_overlay_refresh_due"])
        self.assertEqual(res["logic_overlay_refresh_reason"], "repo_fingerprint_mismatch")

    def test_first_moves_logic_advice_tool_returns_cached_candidate(self):
        self.assertIn("first_moves_logic_advice", self.tools)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "logic_bridge.py"
            target.write_text("x", encoding="utf-8")
            overlay_path = root / "overlay.json"
            overlay_path.write_text(json.dumps({
                "version": 1,
                "projects": {
                    os.path.normcase(os.path.normpath(str(root))): {
                        "path_priors": [{
                            "path": str(target),
                            "score": 0.9,
                            "tags": ["logic", "bridge"],
                            "reason": "mcp cached logic advice",
                        }],
                    },
                },
            }), encoding="utf-8")

            res = self.wms.tool_first_moves_logic_advice({
                "project_root": str(root),
                "prompt": "study logic bridge",
                "logic_overlay_path": str(overlay_path),
                "logic_mode": "cached",
            })

        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["mode"], "cached")
        self.assertEqual(res["candidates"][0]["path"], str(target))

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
