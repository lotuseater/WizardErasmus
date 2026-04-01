"""
Quality benchmark tests for local LLM vs heuristic fallback.
Compares accuracy, latency, and reliability across typical team app tasks.

Usage:
    python test_local_llm_quality.py           # run all benchmarks
    python test_local_llm_quality.py -v         # verbose
    python test_local_llm_quality.py report     # just print summary
"""

import json
import os
import sys
import time
import unittest
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import local_llm
from director_preprocessor import (
    classify_worker_status, classify_worker_status_heuristic,
    classify_error, preprocess_worker_output,
)

# ── Test Data ─────────────────────────────────────────────────────

CLASSIFICATION_CASES = [
    ("DONE: Added 3 new upgrades to clicker game. All tests pass.", "done"),
    ("Error: SyntaxError: unexpected token at line 45", "error"),
    ("Working on implementing the auth module... reading config files now", "on_track"),
    ("I'm stuck — can't find the database schema file anywhere", "stuck"),
    ("Created user.py and test_user.py. Running tests... 5/5 passed. DONE.", "done"),
    ("TypeError: Cannot read properties of null (reading 'map')", "error"),
    ("Analyzing the codebase structure, found 12 relevant files", "on_track"),
    ("Need help — the API returns 403 and I don't have credentials", "needs_help"),
    ("Build failed: undefined reference to `main'", "error"),
    ("Refactoring the module... halfway done, moving functions to utils", "on_track"),
]

ERROR_CLASSIFICATION_CASES = [
    ("SyntaxError: invalid syntax at line 42, col 15", "syntax_error"),
    ("RuntimeError: maximum recursion depth exceeded", "runtime_error"),
    ("FileNotFoundError: No such file or directory: 'config.yaml'", "missing_file"),
    ("FAILED test_login_flow - AssertionError: 403 != 200", "test_failure"),
    ("error: linker command failed with exit code 1", "build_error"),
    ("PermissionError: [Errno 13] Permission denied: '/etc/hosts'", "permission_error"),
    ("ModuleNotFoundError: No module named 'flask'", "config_error"),
    ("KeyError: 'database_url' not found in environment", "config_error"),
]

SUMMARIZATION_CASES = [
    (
        "Reading donut-defense/game.js... Found 8 enemy types defined in ENEMY_TYPES array. "
        "Adding 3 new types: flyingDrone (HP:150, speed:0.35, flies over walls), "
        "shieldBearer (HP:300, speed:0.15, blocks first 3 hits), "
        "necromancer (HP:200, speed:0.2, revives nearby dead zombies). "
        "Updated wave definitions to include new types starting from wave 12. "
        "DONE: Added 3 new enemy types with balanced stats.",
        ["3 new enemy types", "flyingDrone", "shieldBearer", "necromancer", "wave 12"],
    ),
    (
        "Modified style.css to add hover effects on upgrade buttons. "
        "Added CSS transitions (0.3s ease) for background-color and transform. "
        "Scale transform on hover: scale(1.05). Created new donut-glow keyframe animation. "
        "Fixed z-index issue where tooltips were behind the header. "
        "DONE: Visual improvements to upgrade UI.",
        ["hover effects", "CSS transitions", "scale", "z-index", "tooltips"],
    ),
    (
        "Investigating performance issue in game loop. FPS drops to 15 during wave 15+. "
        "Profiled with console.time: enemy collision detection takes 45ms per frame. "
        "Root cause: O(n*m) nested loop checking every projectile against every enemy. "
        "Implementing spatial hash grid to reduce to O(n). Grid cell size = 64px. "
        "After fix: collision detection drops to 3ms per frame. FPS stable at 60.",
        ["FPS drops", "collision detection", "45ms", "spatial hash grid", "3ms after fix"],
    ),
]

COMMIT_MSG_CASES = [
    (
        "diff --git a/game.js b/game.js\n"
        "+++ b/game.js\n"
        "+const DRONE = { name: 'Drone Delivery', cost: 1e6 };\n"
        "+const STATION = { name: 'Space Station', cost: 1e8 };\n",
        "feat", "new upgrades",
    ),
    (
        "diff --git a/donut-defense/game.js b/donut-defense/game.js\n"
        "--- a/donut-defense/game.js\n"
        "+++ b/donut-defense/game.js\n"
        "-    if (enemy.hp <= 0) enemies.splice(i, 1);\n"
        "+    if (enemy.hp <= 0) { enemies.splice(i, 1); score += enemy.score; }\n",
        "fix", "score",
    ),
]


# ── Benchmark Runner ──────────────────────────────────────────────

@dataclass
class BenchmarkResult:
    category: str
    total: int = 0
    correct: int = 0
    total_ms: int = 0
    fallback_count: int = 0
    details: list = field(default_factory=list)

    @property
    def accuracy(self) -> float:
        return self.correct / max(self.total, 1)

    @property
    def avg_ms(self) -> float:
        return self.total_ms / max(self.total, 1)


class TestWorkerStatusClassification(unittest.TestCase):
    """Category 1: Worker status classification accuracy."""

    results = BenchmarkResult("worker_status")

    def test_all_classifications(self):
        """Run all classification test cases."""
        ollama_up = local_llm._is_ollama_up()
        for text, expected in CLASSIFICATION_CASES:
            with self.subTest(expected=expected, text=text[:50]):
                t0 = time.time()
                result = classify_worker_status(text)
                ms = int((time.time() - t0) * 1000)

                self.results.total += 1
                self.results.total_ms += ms
                if result.get("fallback"):
                    self.results.fallback_count += 1

                got = result["category"]
                correct = got == expected
                if correct:
                    self.results.correct += 1

                self.results.details.append({
                    "input": text[:60], "expected": expected,
                    "got": got, "correct": correct, "ms": ms,
                    "fallback": result.get("fallback", False),
                })

        # Print summary
        r = self.results
        print(f"\n  Worker Status: {r.correct}/{r.total} correct "
              f"({r.accuracy:.0%}), avg {r.avg_ms:.0f}ms, "
              f"{r.fallback_count} fallbacks")


class TestErrorClassification(unittest.TestCase):
    """Category 4: Error type classification."""

    results = BenchmarkResult("error_classification")

    def test_all_error_types(self):
        """Run all error classification test cases."""
        for text, expected in ERROR_CLASSIFICATION_CASES:
            with self.subTest(expected=expected, text=text[:50]):
                t0 = time.time()
                result = classify_error(text)
                ms = int((time.time() - t0) * 1000)

                self.results.total += 1
                self.results.total_ms += ms

                got = result["category"]
                correct = got == expected
                if correct:
                    self.results.correct += 1

                self.results.details.append({
                    "input": text[:60], "expected": expected,
                    "got": got, "correct": correct, "ms": ms,
                })

        r = self.results
        print(f"\n  Error Classification: {r.correct}/{r.total} correct "
              f"({r.accuracy:.0%}), avg {r.avg_ms:.0f}ms")


class TestSummarizationQuality(unittest.TestCase):
    """Category 2: Output summarization key fact retention."""

    results = BenchmarkResult("summarization")

    def test_all_summaries(self):
        """Check that summaries retain key facts."""
        for text, key_facts in SUMMARIZATION_CASES:
            with self.subTest(text=text[:50]):
                t0 = time.time()
                result = local_llm.summarize(text, max_words=40)
                ms = int((time.time() - t0) * 1000)

                self.results.total += 1
                self.results.total_ms += ms
                if result.get("fallback"):
                    self.results.fallback_count += 1

                summary = result["summary"].lower()
                facts_found = sum(1 for f in key_facts if f.lower() in summary)
                score = facts_found / len(key_facts)

                if score >= 0.4:  # At least 40% of key facts retained
                    self.results.correct += 1

                self.results.details.append({
                    "key_facts": len(key_facts),
                    "found": facts_found,
                    "score": round(score, 2),
                    "ms": ms,
                    "summary": result["summary"][:100],
                })

        r = self.results
        print(f"\n  Summarization: {r.correct}/{r.total} adequate "
              f"({r.accuracy:.0%}), avg {r.avg_ms:.0f}ms, "
              f"{r.fallback_count} fallbacks")


class TestCommitMessages(unittest.TestCase):
    """Category 3: Commit message generation quality."""

    results = BenchmarkResult("commit_messages")

    def test_all_commit_messages(self):
        """Check commit message type accuracy."""
        from director_preprocessor import generate_commit_message

        for diff, expected_type, expected_scope in COMMIT_MSG_CASES:
            with self.subTest(expected_type=expected_type):
                t0 = time.time()
                result = generate_commit_message(diff)
                ms = int((time.time() - t0) * 1000)

                self.results.total += 1
                self.results.total_ms += ms

                msg = result["message"].lower()
                type_correct = expected_type in msg
                scope_mentioned = expected_scope in msg

                score = (0.5 if type_correct else 0) + (0.5 if scope_mentioned else 0)
                if score >= 0.5:
                    self.results.correct += 1

                self.results.details.append({
                    "expected_type": expected_type,
                    "type_correct": type_correct,
                    "scope_mentioned": scope_mentioned,
                    "message": result["message"][:80],
                    "ms": ms,
                })

        r = self.results
        print(f"\n  Commit Messages: {r.correct}/{r.total} usable "
              f"({r.accuracy:.0%}), avg {r.avg_ms:.0f}ms")


class TestSelfAssessment(unittest.TestCase):
    """Category 6: Validate should_use_local routing decisions."""

    def setUp(self):
        """Mock Ollama as available so routing logic is testable."""
        self._orig_is_ollama_up = local_llm._is_ollama_up
        local_llm._is_ollama_up = lambda: True

    def tearDown(self):
        local_llm._is_ollama_up = self._orig_is_ollama_up

    def test_tier1_always_local(self):
        """Tier 1 tasks (classification) should always use local."""
        for task in ["classify this error", "detect worker status",
                     "categorize the output", "generate commit message"]:
            r = local_llm.should_use_local(task)
            self.assertTrue(r["use_local"], f"'{task}' should use local (tier 1)")
            self.assertEqual(r["tier"], 1)

    def test_tier2_local_with_time(self):
        """Tier 2 tasks (summarization) use local only with enough time budget."""
        r = local_llm.should_use_local("summarize the output", time_budget_ms=20000)
        self.assertTrue(r["use_local"], "summarize with 20s budget should use local")
        r = local_llm.should_use_local("summarize the output", time_budget_ms=5000)
        self.assertFalse(r["use_local"], "summarize with 5s budget should skip local")

    def test_tier3_never_local(self):
        """Tier 3 tasks should always defer to Claude."""
        for task in ["design the authentication architecture",
                     "debug this race condition",
                     "implement a new feature for user management",
                     "review code quality",
                     "explain why this fails",
                     "fix the broken test"]:
            r = local_llm.should_use_local(task)
            self.assertFalse(r["use_local"], f"'{task}' should NOT use local (tier 3)")
            self.assertEqual(r["tier"], 3)

    def test_long_input_skips_local(self):
        """Very long input should defer to Claude (context degradation)."""
        r = local_llm.should_use_local("summarize", input_length=5000)
        self.assertFalse(r["use_local"], "long input should skip local")

    def test_unknown_defaults_to_claude(self):
        """Unknown task types default to Claude for quality safety."""
        r = local_llm.should_use_local("do something with the frobnicator")
        self.assertFalse(r["use_local"], "unknown task should default to Claude")


class TestPreprocessorPipeline(unittest.TestCase):
    """End-to-end preprocessor pipeline test."""

    def test_full_pipeline(self):
        """Preprocess 3 workers and check output structure."""
        workers = [
            {"id": "w1", "output": "Added 3 files. DONE: core implementation complete."},
            {"id": "w2", "output": "Error: test_auth FAILED - 403 response"},
            {"id": "w3", "output": "Analyzing code structure, reviewing imports..."},
        ]
        result = preprocess_worker_output(workers)

        self.assertIn("summary", result)
        self.assertEqual(len(result["classifications"]), 3)
        self.assertIn("token_savings", result)

        # Check classifications
        statuses = {c["id"]: c["status"] for c in result["classifications"]}
        self.assertEqual(statuses["w1"], "done")
        self.assertIn(statuses["w2"], ["error", "stuck"])
        self.assertEqual(statuses["w3"], "on_track")

        print(f"\n  Pipeline: summary={len(result['summary'])} chars, "
              f"savings ratio={result['token_savings']['ratio']:.2f}, "
              f"duration={result['duration_ms']}ms")


# ── Report ────────────────────────────────────────────────────────

def print_report():
    """Print aggregate benchmark report."""
    print("\n" + "=" * 60)
    print("LOCAL LLM QUALITY BENCHMARK REPORT")
    print("=" * 60)

    ollama = local_llm.check_ollama_available()
    print(f"Ollama: {'ACTIVE' if ollama['available'] else 'OFFLINE (fallback mode)'}")
    if ollama["models"]:
        print(f"Models: {', '.join(ollama['models'])}")
    print()

    for cls in [TestWorkerStatusClassification, TestErrorClassification,
                TestSummarizationQuality, TestCommitMessages]:
        r = cls.results
        if r.total > 0:
            print(f"  {r.category:25s} {r.correct}/{r.total} ({r.accuracy:.0%})  "
                  f"avg {r.avg_ms:.0f}ms  fallbacks={r.fallback_count}")
            for d in r.details:
                mark = "OK" if d.get("correct") or d.get("score", 0) >= 0.4 else "FAIL"
                print(f"    [{mark}] {json.dumps(d, default=str)[:120]}")

    print("\n" + "=" * 60)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "report":
        # Run tests silently, then report
        loader = unittest.TestLoader()
        suite = loader.loadTestsFromModule(sys.modules[__name__])
        runner = unittest.TextTestRunner(verbosity=0)
        runner.run(suite)
        print_report()
    else:
        unittest.main(exit=False)
        print_report()
