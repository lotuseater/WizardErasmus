#include <gtest/gtest.h>

#include "index/cognitive_engine.h"

#include <filesystem>

namespace wizard::index {
namespace {

class CognitiveEngineTest : public ::testing::Test {
protected:
    void SetUp() override {
        db_path_ = std::filesystem::temp_directory_path() / "wizard_cognitive_test.db";
        // Start fresh each test
        std::filesystem::remove(db_path_);
        engine_ = std::make_unique<CognitiveEngine>(db_path_);
    }

    void TearDown() override {
        engine_.reset();
        std::filesystem::remove(db_path_);
    }

    std::filesystem::path db_path_;
    std::unique_ptr<CognitiveEngine> engine_;
};

// ═══════════════════════════════════════════════════════════════════════
//  Bayesian Confidence Tests
// ═══════════════════════════════════════════════════════════════════════

TEST_F(CognitiveEngineTest, CreateHypothesisSet) {
    auto ids = engine_->createHypothesisSet("session1", "build failure", {
        {"missing header", 3.0},
        {"wrong cmake config", -2.0},
        {"corrupted build cache", 0.0},
    });
    EXPECT_EQ(ids.size(), 3u);
    EXPECT_GT(ids[0], 0);
    EXPECT_GT(ids[1], 0);
    EXPECT_GT(ids[2], 0);

    // Verify they're stored
    auto h = engine_->getHypothesis(ids[0]);
    ASSERT_TRUE(h.has_value());
    EXPECT_EQ(h->hypothesis, "missing header");
    EXPECT_DOUBLE_EQ(h->prior_db, 3.0);
    EXPECT_DOUBLE_EQ(h->current_db, 3.0);
    EXPECT_EQ(h->status, "active");
}

TEST_F(CognitiveEngineTest, UpdateHypothesisEvidence) {
    auto ids = engine_->createHypothesisSet("s1", "test", {
        {"A", 0.0},
        {"B", 0.0},
    });

    // Add evidence supporting A (+6 db)
    auto updated = engine_->updateHypothesisEvidence(ids[0], "found A in logs", 6.0);
    EXPECT_DOUBLE_EQ(updated.current_db, 6.0);

    // Add more evidence (+10 db)
    updated = engine_->updateHypothesisEvidence(ids[0], "A confirmed by stack trace", 10.0);
    EXPECT_DOUBLE_EQ(updated.current_db, 16.0);

    // Evidence against B (-3 db)
    updated = engine_->updateHypothesisEvidence(ids[1], "B ruled out by test", -3.0);
    EXPECT_DOUBLE_EQ(updated.current_db, -3.0);
}

TEST_F(CognitiveEngineTest, ResolveHypothesis) {
    auto ids = engine_->createHypothesisSet("s1", "test", {
        {"correct one", 10.0},
        {"wrong one", -5.0},
    });

    engine_->resolveHypothesis(ids[0], "correct");
    auto h = engine_->getHypothesis(ids[0]);
    ASSERT_TRUE(h.has_value());
    EXPECT_EQ(h->status, "resolved");
    EXPECT_EQ(h->outcome, "correct");
    EXPECT_GT(h->resolved_at, 0);
}

TEST_F(CognitiveEngineTest, GetHypothesesFiltered) {
    engine_->createHypothesisSet("session_A", "build", {{"h1", 0.0}});
    engine_->createHypothesisSet("session_B", "test", {{"h2", 0.0}});

    auto all = engine_->getHypotheses();
    EXPECT_EQ(all.size(), 2u);

    auto filtered = engine_->getHypotheses("session_A");
    EXPECT_EQ(filtered.size(), 1u);
    EXPECT_EQ(filtered[0].hypothesis, "h1");
}

// ═══════════════════════════════════════════════════════════════════════
//  Calibration Tests
// ═══════════════════════════════════════════════════════════════════════

TEST_F(CognitiveEngineTest, CalibrationLogAndStats) {
    // Log predictions
    int c1 = engine_->logCalibration(15.0, "HIGH", "action1");
    int c2 = engine_->logCalibration(5.0, "MEDIUM", "action2");
    int c3 = engine_->logCalibration(-2.0, "LOW", "action3");
    int c4 = engine_->logCalibration(12.0, "HIGH", "action4");

    // Resolve some
    engine_->resolveCalibration(c1, "success");
    engine_->resolveCalibration(c2, "failure");
    engine_->resolveCalibration(c3, "success");
    engine_->resolveCalibration(c4, "success");

    auto stats = engine_->getCalibrationStats();
    EXPECT_EQ(stats.total, 4);
    EXPECT_EQ(stats.high.total, 2);
    EXPECT_EQ(stats.high.correct, 2);
    EXPECT_DOUBLE_EQ(stats.high.accuracy, 1.0);
    EXPECT_EQ(stats.medium.total, 1);
    EXPECT_EQ(stats.medium.correct, 0);
    EXPECT_DOUBLE_EQ(stats.medium.accuracy, 0.0);
    EXPECT_EQ(stats.low.total, 1);
    EXPECT_EQ(stats.low.correct, 1);
}

TEST_F(CognitiveEngineTest, CalibrationStatsEmpty) {
    auto stats = engine_->getCalibrationStats();
    EXPECT_EQ(stats.total, 0);
}

// ═══════════════════════════════════════════════════════════════════════
//  Production Compilation Tests (ACT-R)
// ═══════════════════════════════════════════════════════════════════════

TEST_F(CognitiveEngineTest, PatternCompilationAfterThreeSuccesses) {
    std::string steps = R"(["read file","edit file","run test"])";

    auto r1 = engine_->recordPatternStep("fix_bug", steps, 1000);
    EXPECT_EQ(r1.count, 1);
    EXPECT_FALSE(r1.compiled);

    auto r2 = engine_->recordPatternStep("fix_bug", steps, 2000);
    EXPECT_EQ(r2.count, 2);
    EXPECT_FALSE(r2.compiled);

    auto r3 = engine_->recordPatternStep("fix_bug", steps, 1500);
    EXPECT_EQ(r3.count, 3);
    EXPECT_TRUE(r3.compiled);

    // Verify in DB
    auto p = engine_->getPattern("fix_bug");
    ASSERT_TRUE(p.has_value());
    EXPECT_EQ(p->success_count, 3);
    EXPECT_TRUE(p->isCompiled());
    // Average: (1000 + 2000 + 1500) / 3 = 1500
    EXPECT_EQ(p->avg_duration_ms, 1500);
}

TEST_F(CognitiveEngineTest, PatternFailureDecompiles) {
    std::string steps = R"(["step1","step2"])";

    // 3 successes = compiled
    engine_->recordPatternStep("fragile", steps, 100);
    engine_->recordPatternStep("fragile", steps, 100);
    engine_->recordPatternStep("fragile", steps, 100);

    auto p = engine_->getPattern("fragile");
    ASSERT_TRUE(p.has_value());
    EXPECT_TRUE(p->isCompiled());

    // 2 failures: fail_count * 2 = 4 > success_count = 3 → decompiled
    engine_->recordPatternFailure("fragile");
    engine_->recordPatternFailure("fragile");

    p = engine_->getPattern("fragile");
    ASSERT_TRUE(p.has_value());
    EXPECT_FALSE(p->isCompiled());  // fail_count=2, 2*2=4 > 3
}

TEST_F(CognitiveEngineTest, GetCompiledPatterns) {
    std::string steps = R"(["s1"])";
    // "good" gets 5 successes
    for (int i = 0; i < 5; ++i)
        engine_->recordPatternStep("good", steps);
    // "bad" gets 1 success
    engine_->recordPatternStep("bad", steps);

    auto compiled = engine_->getCompiledPatterns();
    EXPECT_EQ(compiled.size(), 1u);
    EXPECT_EQ(compiled[0].pattern_name, "good");
}

TEST_F(CognitiveEngineTest, FindMatchingPattern) {
    std::string steps = R"(["read error log","find root cause","fix"])";
    for (int i = 0; i < 3; ++i)
        engine_->recordPatternStep("debug_crash", steps);

    auto matches = engine_->findMatchingPattern("read error");
    EXPECT_EQ(matches.size(), 1u);
    EXPECT_EQ(matches[0].pattern_name, "debug_crash");
}

TEST_F(CognitiveEngineTest, PreconditionsMerge) {
    std::string steps = R"(["build","test"])";
    engine_->recordPatternStep("deploy", steps, 0, R"(["cmake installed"])");
    engine_->recordPatternStep("deploy", steps, 0, R"(["tests passing"])");

    auto p = engine_->getPattern("deploy");
    ASSERT_TRUE(p.has_value());
    // Second call should have updated preconditions
    EXPECT_FALSE(p->preconditions.empty());
}

// ═══════════════════════════════════════════════════════════════════════
//  Impasse Detection Tests (SOAR)
// ═══════════════════════════════════════════════════════════════════════

TEST_F(CognitiveEngineTest, CreateAndResolveImpasse) {
    int id = engine_->createImpasse("fix build", "linker error LNK2019", 3);
    EXPECT_GT(id, 0);

    auto imp = engine_->getImpasse(id);
    ASSERT_TRUE(imp.has_value());
    EXPECT_EQ(imp->original_goal, "fix build");
    EXPECT_EQ(imp->stuck_description, "linker error LNK2019");
    EXPECT_EQ(imp->attempts, 3);
    EXPECT_EQ(imp->status, "open");

    // Set subgoal
    engine_->setImpasseSubgoal(id, "check missing symbol definition");
    imp = engine_->getImpasse(id);
    EXPECT_EQ(imp->status, "investigating");
    EXPECT_EQ(imp->subgoal, "check missing symbol definition");

    // Resolve
    engine_->resolveImpasse(id, "added missing .cpp to CMakeLists.txt");
    imp = engine_->getImpasse(id);
    EXPECT_EQ(imp->status, "resolved");
    EXPECT_EQ(imp->resolution, "added missing .cpp to CMakeLists.txt");
    EXPECT_GT(imp->resolved_at, 0);
}

TEST_F(CognitiveEngineTest, FindSimilarImpasse) {
    // Create and resolve a past impasse
    int id1 = engine_->createImpasse("fix cmake build", "undefined reference to symbol", 4);
    engine_->resolveImpasse(id1, "add source file to CMakeLists.txt");

    // Search for similar
    auto similar = engine_->findSimilarImpasse("cmake build fails with undefined reference");
    ASSERT_GE(similar.size(), 1u);
    EXPECT_EQ(similar[0].resolution, "add source file to CMakeLists.txt");
}

TEST_F(CognitiveEngineTest, GetOpenImpasses) {
    engine_->createImpasse("goal1", "stuck1", 2);
    int id2 = engine_->createImpasse("goal2", "stuck2", 3);
    engine_->resolveImpasse(id2, "fixed");

    auto open = engine_->getOpenImpasses();
    EXPECT_EQ(open.size(), 1u);
    EXPECT_EQ(open[0].original_goal, "goal1");
}

TEST_F(CognitiveEngineTest, FindSimilarImpasseNoResults) {
    auto similar = engine_->findSimilarImpasse("completely unrelated topic");
    EXPECT_TRUE(similar.empty());
}

// ═══════════════════════════════════════════════════════════════════════
//  Utility Tests
// ═══════════════════════════════════════════════════════════════════════

TEST_F(CognitiveEngineTest, DbToProbability) {
    // 0 db = 50% (even odds)
    EXPECT_NEAR(CognitiveEngine::dbToProbability(0.0), 0.5, 0.001);
    // +10 db = 10:1 = ~90.9%
    EXPECT_NEAR(CognitiveEngine::dbToProbability(10.0), 0.909, 0.001);
    // -10 db = 1:10 = ~9.1%
    EXPECT_NEAR(CognitiveEngine::dbToProbability(-10.0), 0.091, 0.001);
    // +20 db = 100:1 = ~99%
    EXPECT_NEAR(CognitiveEngine::dbToProbability(20.0), 0.990, 0.001);
    // Extreme
    EXPECT_NEAR(CognitiveEngine::dbToProbability(100.0), 1.0, 0.001);
    EXPECT_NEAR(CognitiveEngine::dbToProbability(-100.0), 0.0, 0.001);
}

TEST_F(CognitiveEngineTest, ProbabilityToDb) {
    EXPECT_NEAR(CognitiveEngine::probabilityToDb(0.5), 0.0, 0.1);
    EXPECT_NEAR(CognitiveEngine::probabilityToDb(0.909), 10.0, 0.2);
    EXPECT_NEAR(CognitiveEngine::probabilityToDb(0.99), 20.0, 0.5);
}

TEST_F(CognitiveEngineTest, DbToLevel) {
    EXPECT_STREQ(CognitiveEngine::dbToLevel(15.0), "HIGH");
    EXPECT_STREQ(CognitiveEngine::dbToLevel(5.0), "MEDIUM");
    EXPECT_STREQ(CognitiveEngine::dbToLevel(-5.0), "LOW");
    EXPECT_STREQ(CognitiveEngine::dbToLevel(0.0), "LOW");  // boundary: 0 is not > 0
    EXPECT_STREQ(CognitiveEngine::dbToLevel(0.1), "MEDIUM");
}

TEST_F(CognitiveEngineTest, EngineOpens) {
    EXPECT_TRUE(engine_->isOpen());
}

// ═══════════════════════════════════════════════════════════════════════
//  Integration-style: full Bayesian workflow
// ═══════════════════════════════════════════════════════════════════════

TEST_F(CognitiveEngineTest, FullBayesianWorkflow) {
    // Create hypotheses
    auto ids = engine_->createHypothesisSet("debug", "app crash", {
        {"null pointer", 3.0},
        {"stack overflow", 0.0},
        {"out of memory", -3.0},
    });
    ASSERT_EQ(ids.size(), 3u);

    // Add evidence: stack trace points to null deref
    engine_->updateHypothesisEvidence(ids[0], "stack trace shows nullptr access", 10.0);
    engine_->updateHypothesisEvidence(ids[1], "stack depth normal", -6.0);
    engine_->updateHypothesisEvidence(ids[2], "memory usage <50%", -10.0);

    // Check posteriors
    auto h0 = engine_->getHypothesis(ids[0]);
    auto h1 = engine_->getHypothesis(ids[1]);
    auto h2 = engine_->getHypothesis(ids[2]);

    EXPECT_GT(h0->current_db, h1->current_db);
    EXPECT_GT(h1->current_db, h2->current_db);

    // Resolve
    engine_->resolveHypothesis(ids[0], "correct");
    engine_->resolveHypothesis(ids[1], "incorrect");
    engine_->resolveHypothesis(ids[2], "incorrect");

    // Verify all resolved
    auto active = engine_->getHypotheses("debug", "", "active");
    EXPECT_TRUE(active.empty());
}

} // namespace
} // namespace wizard::index
