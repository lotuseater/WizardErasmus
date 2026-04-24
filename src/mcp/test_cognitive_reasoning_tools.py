"""
Cognitive reasoning tool tests split out of test_cognitive_tools.py.
"""

import os
import tempfile

import pytest


TEST_DB = os.path.join(tempfile.gettempdir(), f"wizard_test_cognitive_reasoning_{os.getpid()}.db")
os.environ["WIZARD_DB"] = TEST_DB

import wizard_db as db
import wizard_mcp_server as mcp
from wizard_db_reasoning import _beta_variance, _db_to_probability, _probability_to_db


db.DEFAULT_DB_PATH = TEST_DB
mcp._db = db


@pytest.fixture(autouse=True)
def clean_db():
    db.init_db()
    with db.get_db() as conn:
        conn.execute("DELETE FROM structured_memory")
        conn.execute("DELETE FROM memory_edges")
        conn.execute("DELETE FROM working_memory")
        conn.execute("DELETE FROM prolog_facts")
        conn.execute("DELETE FROM bayesian_hypotheses")
        conn.execute("DELETE FROM calibration_log")
        conn.execute("DELETE FROM production_patterns")
        conn.execute("DELETE FROM impasse_log")
        conn.execute("DELETE FROM defeaters")
        conn.execute("DELETE FROM belief_revision_log")
        conn.execute("DELETE FROM metacognitive_log")
        try:
            conn.execute("DELETE FROM tool_usage_log")
        except Exception:
            pass
        try:
            conn.execute("INSERT INTO memory_fts(memory_fts) VALUES('rebuild')")
        except Exception:
            pass
        try:
            conn.execute("DELETE FROM vec_memory")
        except Exception:
            pass
    yield


class TestBayesianConfidence:
    """Tests for the Bayesian evidence-in-decibels confidence system."""

    def test_bayesian_basic_two_hypotheses(self):
        result = mcp.tool_bayesian_confidence({
            "task": "Why is the build failing?",
            "hypotheses": [
                {"name": "missing header", "prior_db": 0},
                {"name": "wrong compiler flag", "prior_db": 0},
            ],
        })
        assert result["status"] == "ok"
        assert len(result["hypotheses"]) == 2
        assert result["separation_db"] == 0.0

    def test_bayesian_with_prior(self):
        result = mcp.tool_bayesian_confidence({
            "task": "What caused the crash?",
            "hypotheses": [
                {"name": "null pointer", "prior_db": 10},
                {"name": "stack overflow", "prior_db": -5},
            ],
        })
        assert result["best"] == "null pointer"
        assert result["separation_db"] == 15.0

    def test_bayesian_with_evidence(self):
        result = mcp.tool_bayesian_confidence({
            "task": "Is the bug in module A or B?",
            "hypotheses": [
                {"name": "module A", "prior_db": 0},
                {"name": "module B", "prior_db": 0},
            ],
            "evidence": [
                {
                    "description": "error trace points to A",
                    "supports_hypothesis": "module A",
                    "strength_db": 10,
                }
            ],
        })
        assert result["best"] == "module A"
        assert result["hypotheses"][0]["posterior_db"] > 0

    def test_bayesian_auto_creates_complement(self):
        result = mcp.tool_bayesian_confidence({
            "task": "Is this a race condition?",
            "hypotheses": [{"name": "race condition", "prior_db": 3}],
        })
        assert len(result["hypotheses"]) == 2

    def test_bayesian_logs_calibration(self):
        mcp.tool_bayesian_confidence({
            "task": "test calibration logging",
            "hypotheses": [
                {"name": "A", "prior_db": 5},
                {"name": "B", "prior_db": -5},
            ],
        })
        stats = db.get_calibration_stats()
        assert stats["total"] == 0
        with db.get_db() as conn:
            total = conn.execute("SELECT COUNT(*) as c FROM calibration_log").fetchone()["c"]
        assert total >= 1

    def test_update_evidence(self):
        ids = db.create_hypothesis_set("test", "test task", [
            {"name": "H1", "prior_db": 0},
            {"name": "H2", "prior_db": 0},
        ])
        result = mcp.tool_update_evidence({
            "hypothesis_id": ids[0],
            "evidence": "Found the smoking gun",
            "strength_db": 10.0,
        })
        assert result["status"] == "ok"
        assert result["current_db"] == 10.0
        assert result["level"] == "MEDIUM"

    def test_resolve_hypothesis(self):
        ids = db.create_hypothesis_set("test", "test task", [{"name": "correct one", "prior_db": 10}])
        result = mcp.tool_resolve_hypothesis({
            "hypothesis_id": ids[0],
            "outcome": "correct",
        })
        assert result["status"] == "ok"
        hyps = db.get_hypotheses(session_id="test", status="resolved")
        assert len(hyps) == 1
        assert hyps[0]["outcome"] == "correct"


class TestP1BetaBinomialPosterior:
    def test_helpers_db_probability_roundtrip(self):
        for db_val in (-30, -10, -3, 0, 3, 10, 30):
            p = _db_to_probability(db_val)
            db_back = _probability_to_db(p)
            assert abs(db_back - db_val) < 1e-6

    def test_helper_probability_50_50_at_zero_db(self):
        assert abs(_db_to_probability(0.0) - 0.5) < 1e-9

    def test_helper_beta_variance_decreases_with_evidence(self):
        v_prior = _beta_variance(5.0, 5.0)
        v_some = _beta_variance(15.0, 5.0)
        v_lots = _beta_variance(50.0, 5.0)
        assert v_some < v_prior
        assert v_lots < v_some

    def test_create_initialises_alpha_beta_from_prior(self):
        ids = db.create_hypothesis_set(
            "test_p1",
            "init from prior",
            [
                {"name": "neutral", "prior_db": 0.0},
                {"name": "biased high", "prior_db": 10.0},
            ],
        )
        with db.get_db() as conn:
            rows = {
                r["hypothesis"]: dict(r)
                for r in conn.execute(
                    "SELECT * FROM bayesian_hypotheses WHERE id IN (?, ?)",
                    (ids[0], ids[1]),
                ).fetchall()
            }
        assert abs(rows["neutral"]["alpha"] - 5.0) < 1e-6
        assert abs(rows["neutral"]["beta"] - 5.0) < 1e-6
        assert rows["biased high"]["alpha"] > rows["biased high"]["beta"]
        assert rows["biased high"]["beta"] >= 1.0

    def test_supporting_evidence_increases_alpha_only(self):
        ids = db.create_hypothesis_set("test_p1", "alpha grows", [{"name": "H", "prior_db": 0.0}])
        before = db.get_hypotheses(session_id="test_p1", status="active")[0]
        result = db.update_hypothesis_evidence(ids[0], "support evidence", 10.0)
        assert result["alpha"] > before["alpha"]
        assert abs(result["beta"] - before["beta"]) < 1e-6

    def test_against_evidence_increases_beta_only(self):
        ids = db.create_hypothesis_set("test_p1", "beta grows", [{"name": "H", "prior_db": 0.0}])
        before = db.get_hypotheses(session_id="test_p1", status="active")[0]
        result = db.update_hypothesis_evidence(ids[0], "disconfirming", -10.0)
        assert result["beta"] > before["beta"]
        assert abs(result["alpha"] - before["alpha"]) < 1e-6

    def test_posterior_variance_strictly_decreases_with_consistent_evidence(self):
        ids = db.create_hypothesis_set("test_p1", "variance shrinks", [{"name": "H", "prior_db": 0.0}])
        variances = []
        for i in range(5):
            result = db.update_hypothesis_evidence(ids[0], f"consistent supporting observation #{i}", 10.0)
            variances.append(result["posterior_variance"])
        for i in range(1, len(variances)):
            assert variances[i] < variances[i - 1]

    def test_distinguishes_10_observations_from_2(self):
        ids_a = db.create_hypothesis_set("test_p1", "few obs", [{"name": "A", "prior_db": 0.0}])
        for _ in range(2):
            result_a = db.update_hypothesis_evidence(ids_a[0], "obs", 5.0)
        ids_b = db.create_hypothesis_set("test_p1", "many obs", [{"name": "B", "prior_db": 0.0}])
        for _ in range(10):
            result_b = db.update_hypothesis_evidence(ids_b[0], "obs", 5.0)
        assert result_b["posterior_variance"] < result_a["posterior_variance"]
        assert result_b["observation_count"] > result_a["observation_count"]
        assert result_b["current_db"] > result_a["current_db"]

    def test_posterior_probability_matches_alpha_beta(self):
        ids = db.create_hypothesis_set("test_p1", "p matches", [{"name": "H", "prior_db": 5.0}])
        for db_val in (10.0, 5.0, 7.0, -8.0):
            result = db.update_hypothesis_evidence(ids[0], "ev", db_val)
            expected_p = result["alpha"] / (result["alpha"] + result["beta"])
            assert abs(result["posterior_probability"] - round(expected_p, 4)) < 1e-3

    def test_mcp_tool_surfaces_beta_fields(self):
        result = mcp.tool_bayesian_confidence({
            "task": "P1 surface check",
            "hypotheses": [
                {"name": "h_with_evidence", "prior_db": 0},
                {"name": "h_complement", "prior_db": 0},
            ],
            "evidence": [
                {"description": "strong support", "supports_hypothesis": "h_with_evidence", "strength_db": 10}
            ],
        })
        supported = next(r for r in result["hypotheses"] if r["hypothesis"] == "h_with_evidence")
        for required in ("alpha", "beta", "posterior_probability", "posterior_variance", "observation_count"):
            assert required in supported
        assert supported["alpha"] > 5.0
        assert 0.0 < supported["posterior_probability"] < 1.0
        assert supported["posterior_variance"] > 0.0


class TestMultiHypothesis:
    def test_requires_two_hypotheses(self):
        result = mcp.tool_multi_hypothesis({
            "problem": "test",
            "hypotheses": [{"name": "only one"}],
        })
        assert result["status"] == "error"

    def test_scores_hypotheses_by_evidence(self):
        result = mcp.tool_multi_hypothesis({
            "problem": "Why is the API slow?",
            "hypotheses": [
                {"name": "database query", "prior_db": 3, "evidence_for": [{"description": "slow query in logs", "strength_db": 10}], "evidence_against": []},
                {"name": "network latency", "prior_db": 0, "evidence_for": [], "evidence_against": [{"description": "ping is normal", "strength_db": 6}]},
            ],
        })
        assert result["best"] == "database query"
        assert result["hypotheses"][0]["posterior_db"] > result["hypotheses"][1]["posterior_db"]

    def test_close_hypotheses_suggest_investigation(self):
        result = mcp.tool_multi_hypothesis({
            "problem": "Source of the bug",
            "hypotheses": [
                {"name": "off by one", "prior_db": 1},
                {"name": "null check missing", "prior_db": 0},
            ],
        })
        assert "INVESTIGATE" in result["action"] or "LEAN" in result["action"]

    def test_all_unlikely_warns(self):
        result = mcp.tool_multi_hypothesis({
            "problem": "Mystery bug",
            "hypotheses": [{"name": "H1", "prior_db": -10}, {"name": "H2", "prior_db": -10}],
        })
        assert "ALL hypotheses unlikely" in result["action"]

    def test_converts_db_to_probability(self):
        result = mcp.tool_multi_hypothesis({
            "problem": "Test conversion",
            "hypotheses": [{"name": "certain", "prior_db": 20}, {"name": "unlikely", "prior_db": -20}],
        })
        assert result["hypotheses"][0]["probability"] > 0.9
        assert result["hypotheses"][1]["probability"] < 0.1

    def test_memory_integration(self):
        mcp.tool_save_memory({
            "memory_type": "episodic",
            "title": "DPI scaling fix",
            "content": "Fixed DPI scaling issue by using SetProcessDPIAware. Success.",
            "keywords": "dpi,scaling,fix",
        })
        result = mcp.tool_multi_hypothesis({
            "problem": "Windows DPI rendering wrong",
            "hypotheses": [{"name": "DPI scaling", "prior_db": 0}, {"name": "Font rendering", "prior_db": 0}],
        })
        dpi = next(h for h in result["hypotheses"] if h["hypothesis"] == "DPI scaling")
        font = next(h for h in result["hypotheses"] if h["hypothesis"] == "Font rendering")
        assert dpi["posterior_db"] > font["posterior_db"]

    def test_irrelevant_memory_does_not_bias_hypothesis(self):
        mcp.tool_save_memory({
            "memory_type": "episodic",
            "title": "SQLite WAL cleanup",
            "content": "Fixed WAL checkpoint issue after schema migration. Success.",
            "keywords": "sqlite,wal,migration",
        })
        result = mcp.tool_multi_hypothesis({
            "problem": "Windows DPI rendering wrong",
            "hypotheses": [{"name": "DPI scaling", "prior_db": 0}, {"name": "Font rendering", "prior_db": 0}],
        })
        dpi = next(h for h in result["hypotheses"] if h["hypothesis"] == "DPI scaling")
        font = next(h for h in result["hypotheses"] if h["hypothesis"] == "Font rendering")
        assert dpi["posterior_db"] == 0
        assert font["posterior_db"] == 0


class TestProductionCompilation:
    def test_record_new_pattern(self):
        result = mcp.tool_record_procedure({
            "pattern_name": "cmake_build",
            "steps": ["cmake --preset default", "cmake --build build", "ctest"],
        })
        assert result["status"] == "ok"
        assert result["count"] == 1
        assert result["compiled"] is False

    def test_compile_after_three(self):
        for _ in range(3):
            result = mcp.tool_record_procedure({
                "pattern_name": "deploy_mcp",
                "steps": ["git add .", "git commit", "restart server"],
            })
        assert result["compiled"] is True
        assert result["count"] == 3

    def test_compiled_creates_procedural_memory(self):
        for _ in range(3):
            mcp.tool_record_procedure({
                "pattern_name": "test_workflow",
                "steps": ["lint", "test", "build"],
            })
        memories = db.recall_memories(query="test_workflow", memory_type="procedural")
        assert len(memories) >= 1
        assert "Compiled procedure" in memories[0]["title"]

    def test_recall_compiled_procedure(self):
        for _ in range(3):
            mcp.tool_record_procedure({
                "pattern_name": "fix_build",
                "steps": ["read error", "edit file", "rebuild"],
            })
        result = mcp.tool_recall_procedure({"query": "fix_build"})
        assert result["found"] is True
        assert result["pattern"] == "fix_build"
        assert len(result["steps"]) == 3

    def test_recall_nonexistent_returns_not_found(self):
        result = mcp.tool_recall_procedure({"query": "nonexistent_pattern"})
        assert result["found"] is False

    def test_failure_tracking(self):
        for _ in range(3):
            mcp.tool_record_procedure({
                "pattern_name": "flaky_pattern",
                "steps": ["step1", "step2"],
            })
        for _ in range(5):
            mcp.tool_record_procedure({
                "pattern_name": "flaky_pattern",
                "steps": ["step1", "step2"],
                "success": False,
            })
        compiled = db.get_compiled_patterns()
        flaky = [pattern for pattern in compiled if pattern["pattern_name"] == "flaky_pattern"]
        assert len(flaky) == 0


class TestImpasseLearning:
    def test_detect_impasse_basic(self):
        result = mcp.tool_detect_impasse({
            "original_goal": "Fix the cmake build",
            "stuck_on": "Linker error LNK2019: unresolved external symbol",
            "attempts": 4,
            "approaches_tried": ["added library path", "changed link order", "checked exports"],
        })
        assert result["status"] == "ok"
        assert result["impasse_id"] > 0
        assert len(result["subgoal_suggestions"]) > 0
        assert "STOP RETRYING" in result["action"]

    def test_detect_impasse_build_specific(self):
        result = mcp.tool_detect_impasse({
            "original_goal": "Compile project",
            "stuck_on": "cmake configuration fails",
            "attempts": 3,
        })
        suggestions = " ".join(result["subgoal_suggestions"])
        assert any(word in suggestions.lower() for word in ["error", "dependencies", "verbose", "build"])

    def test_resolve_impasse_saves_memory(self):
        result = mcp.tool_detect_impasse({
            "original_goal": "Deploy service",
            "stuck_on": "Port already in use",
            "attempts": 3,
        })
        mcp.tool_resolve_impasse({
            "impasse_id": result["impasse_id"],
            "resolution": "Kill the old process with lsof -i :8080 | kill",
            "subgoal_used": "Find what's using port 8080",
        })
        memories = db.recall_memories(query="impasse resolution port", memory_type="procedural")
        assert len(memories) >= 1

    def test_past_resolutions_recalled(self):
        impasse_id = db.create_impasse("Fix build", "link error with boost", 3)
        db.resolve_impasse(impasse_id, "Install boost-dev package")
        result = mcp.tool_detect_impasse({
            "original_goal": "Fix build system",
            "stuck_on": "link error with boost library",
            "attempts": 3,
        })
        assert len(result["past_resolutions"]) >= 1
        assert "boost" in result["past_resolutions"][0]["resolution"].lower()

    def test_reflect_triggers_impasse_hint(self):
        result = mcp.tool_reflect({
            "goal": "Fix the failing test",
            "current_state": "Still failing after multiple changes",
            "attempts_on_current_step": 4,
        })
        assert result["circular_detected"] is True
        recommendations = " ".join(result["recommendations"])
        assert "IMPASSE" in recommendations or "detect_impasse" in recommendations


class TestMemoryChunking:
    def test_no_chunks_without_coactivation(self):
        result = mcp.tool_chunk_memories({})
        assert result["candidates"] == 0

    def test_find_chunkable_after_coactivation(self):
        id1 = db.save_memory("semantic", "CMake basics", "How to configure CMake", keywords="cmake,build")
        id2 = db.save_memory("semantic", "Ninja build", "Using Ninja with CMake", keywords="ninja,cmake")
        db.add_edge(id1, id2, "co_activated", weight=4.0)
        with db.get_db() as conn:
            conn.execute(
                "UPDATE memory_edges SET co_activation_count = 10 WHERE source_id = ? AND target_id = ?",
                (id1, id2),
            )
        result = mcp.tool_chunk_memories({"auto_chunk": False})
        assert result["candidates"] >= 1

    def test_auto_chunk_creates_merged_memory(self):
        id1 = db.save_memory("semantic", "Python async", "asyncio patterns", keywords="python,async")
        id2 = db.save_memory("semantic", "Python await", "await usage patterns", keywords="python,await")
        db.add_edge(id1, id2, "co_activated", weight=4.0)
        with db.get_db() as conn:
            conn.execute(
                "UPDATE memory_edges SET co_activation_count = 10 WHERE source_id = ? AND target_id = ?",
                (id1, id2),
            )
        result = mcp.tool_chunk_memories({"auto_chunk": True})
        assert len(result["chunks_created"]) >= 1
        chunk_id = result["chunks_created"][0]["chunk_id"]
        with db.get_db() as conn:
            chunk = conn.execute("SELECT * FROM structured_memory WHERE id = ?", (chunk_id,)).fetchone()
        assert chunk is not None
        assert chunk["source"] == "chunked"

    def test_consolidation_reports_chunkable(self):
        result = mcp.tool_memory_consolidate({})
        assert "chunkable_pairs" in result


class TestCalibrationTracking:
    def test_log_and_resolve_calibration(self):
        calibration_id = db.log_calibration(10.0, "HIGH", "Edit security file")
        db.resolve_calibration(calibration_id, "success")
        stats = db.get_calibration_stats()
        assert stats["total"] == 1
        assert stats["by_level"]["HIGH"]["correct"] == 1

    def test_calibration_accuracy_computation(self):
        for _ in range(3):
            calibration_id = db.log_calibration(15.0, "HIGH", "Easy task")
            db.resolve_calibration(calibration_id, "success")
        for _ in range(2):
            calibration_id = db.log_calibration(12.0, "HIGH", "Medium task")
            db.resolve_calibration(calibration_id, "failure")
        stats = db.get_calibration_stats()
        assert stats["by_level"]["HIGH"]["total"] == 5
        assert stats["by_level"]["HIGH"]["correct"] == 3
        assert stats["by_level"]["HIGH"]["accuracy"] == 0.6

    def test_confidence_check_logs_calibration(self):
        mcp.tool_confidence_check({
            "action": "Edit the governor module",
            "have_read_target": True,
            "dependencies_clear": True,
        })
        with db.get_db() as conn:
            count = conn.execute("SELECT COUNT(*) as c FROM calibration_log").fetchone()["c"]
        assert count >= 1

    def test_calibration_stats_tool(self):
        result = mcp.tool_calibration_stats({})
        assert result["status"] == "ok"

    def test_record_outcome_tool(self):
        calibration_id = db.log_calibration(8.0, "HIGH", "Test action")
        result = mcp.tool_record_outcome({"calibration_id": calibration_id, "outcome": "success"})
        assert result["status"] == "ok"
