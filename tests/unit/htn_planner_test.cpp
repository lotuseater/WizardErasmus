#include <gtest/gtest.h>

#include "index/htn_planner.h"

#include <filesystem>

namespace wizard::index {
namespace {

class HtnPlannerTest : public ::testing::Test {
protected:
    void SetUp() override {
        db_path_ = std::filesystem::temp_directory_path() / "wizard_htn_test.db";
        std::filesystem::remove(db_path_);
        planner_ = std::make_unique<HtnPlanner>(db_path_);
    }

    void TearDown() override {
        planner_.reset();
        std::filesystem::remove(db_path_);
    }

    // Helper: register a simple build domain
    void seedSimpleDomain() {
        planner_->registerTask("compile",        true,  "build");
        planner_->registerTask("run_tests",      true,  "test");
        planner_->registerTask("configure_cmake", true, "build");
        planner_->registerTask("lint",           true,  "quality");
        planner_->registerTask("build_project",  false, "build");
        planner_->registerTask("build_and_test", false, "build");
        planner_->registerTask("full_ci",        false, "build");

        planner_->registerMethod("build_project", "cmake_build",
            R"(["cmake_available"])",
            R"(["configure_cmake","compile"])",
            R"(["binary_built"])",
            10.0);

        planner_->registerMethod("build_and_test", "bt_method",
            R"(["cmake_available"])",
            R"(["build_project","run_tests"])",
            R"(["binary_built","tests_passed"])",
            10.0);

        planner_->registerMethod("full_ci", "ci_method",
            R"(["cmake_available"])",
            R"(["build_and_test","lint"])",
            R"(["binary_built","tests_passed","linted"])",
            10.0);
    }

    std::filesystem::path db_path_;
    std::unique_ptr<HtnPlanner> planner_;
};

// ═══════════════════════════════════════════════════════════════════════
//  Task Management Tests
// ═══════════════════════════════════════════════════════════════════════

TEST_F(HtnPlannerTest, RegisterAndGetTask) {
    int id = planner_->registerTask("compile", true, "build", "Run compiler");
    EXPECT_GT(id, 0);

    auto task = planner_->getTask("compile");
    ASSERT_TRUE(task.has_value());
    EXPECT_EQ(task->name, "compile");
    EXPECT_TRUE(task->is_primitive);
    EXPECT_EQ(task->domain, "build");
}

TEST_F(HtnPlannerTest, RegisterTaskIdempotent) {
    int id1 = planner_->registerTask("compile", true, "build");
    int id2 = planner_->registerTask("compile", true, "build");
    EXPECT_EQ(id1, id2);  // Same task, same ID
}

TEST_F(HtnPlannerTest, GetTasksByDomain) {
    planner_->registerTask("compile", true, "build");
    planner_->registerTask("run_tests", true, "test");
    planner_->registerTask("lint", true, "quality");

    auto build_tasks = planner_->getTasks("build");
    EXPECT_EQ(build_tasks.size(), 1u);

    auto all_tasks = planner_->getTasks();
    EXPECT_EQ(all_tasks.size(), 3u);
}

// ═══════════════════════════════════════════════════════════════════════
//  Method Management Tests
// ═══════════════════════════════════════════════════════════════════════

TEST_F(HtnPlannerTest, RegisterAndGetMethod) {
    planner_->registerTask("build_project", false, "build");
    int id = planner_->registerMethod("build_project", "cmake_build",
        R"(["cmake_available"])",
        R"(["configure_cmake","compile"])",
        R"(["binary_built"])",
        10.0);
    EXPECT_GT(id, 0);

    auto method = planner_->getMethod("cmake_build");
    ASSERT_TRUE(method.has_value());
    EXPECT_EQ(method->task_name, "build_project");
    EXPECT_EQ(method->method_name, "cmake_build");
    EXPECT_DOUBLE_EQ(method->priority, 10.0);
}

TEST_F(HtnPlannerTest, MethodSuccessRateTracking) {
    planner_->registerTask("build", false);
    planner_->registerMethod("build", "method_a", "[]", R"(["step1"])", "[]", 5.0);

    // Initial success rate
    auto m = planner_->getMethod("method_a");
    ASSERT_TRUE(m.has_value());
    EXPECT_EQ(m->success_count, 0);
    EXPECT_EQ(m->fail_count, 0);

    // Record outcomes
    planner_->recordMethodOutcome("method_a", true);
    planner_->recordMethodOutcome("method_a", true);
    planner_->recordMethodOutcome("method_a", false);

    m = planner_->getMethod("method_a");
    EXPECT_EQ(m->success_count, 2);
    EXPECT_EQ(m->fail_count, 1);
    EXPECT_NEAR(m->successRate(), 0.667, 0.01);
}

TEST_F(HtnPlannerTest, MethodsOrderedByPriorityAndSuccess) {
    planner_->registerTask("deploy", false);

    planner_->registerMethod("deploy", "safe_deploy", "[]", R"(["step1"])", "[]", 10.0);
    planner_->registerMethod("deploy", "quick_deploy", "[]", R"(["step1"])", "[]", 3.0);

    auto methods = planner_->getMethodsForTask("deploy");
    ASSERT_EQ(methods.size(), 2u);
    EXPECT_EQ(methods[0].method_name, "safe_deploy");  // Higher priority first
}

// ═══════════════════════════════════════════════════════════════════════
//  Precondition/Postcondition Tests
// ═══════════════════════════════════════════════════════════════════════

TEST_F(HtnPlannerTest, PreconditionChecking) {
    planner_->registerTask("build", false);
    planner_->registerMethod("build", "cmake_build",
        R"(["cmake_available","vcpkg_ready"])",
        R"(["configure","compile"])",
        R"(["binary_built"])",
        10.0);

    auto method = planner_->getMethod("cmake_build");
    ASSERT_TRUE(method.has_value());

    // Missing preconditions
    WorldState state1;
    state1.add("cmake_available");
    EXPECT_FALSE(planner_->checkPreconditions(*method, state1));  // Missing vcpkg_ready

    // All preconditions met
    WorldState state2;
    state2.add("cmake_available");
    state2.add("vcpkg_ready");
    EXPECT_TRUE(planner_->checkPreconditions(*method, state2));
}

TEST_F(HtnPlannerTest, PostconditionChecking) {
    planner_->registerTask("build", false);
    planner_->registerMethod("build", "cmake_build",
        "[]",
        R"(["compile"])",
        R"(["binary_built","tests_ready"])",
        10.0);

    auto method = planner_->getMethod("cmake_build");

    WorldState state;
    state.add("binary_built");
    EXPECT_FALSE(planner_->checkPostconditions(*method, state));  // Missing tests_ready

    state.add("tests_ready");
    EXPECT_TRUE(planner_->checkPostconditions(*method, state));
}

TEST_F(HtnPlannerTest, EmptyPreconditionsAlwaysSatisfied) {
    planner_->registerTask("trivial", false);
    planner_->registerMethod("trivial", "no_pre",
        R"([])", R"(["step1"])", R"([])", 5.0);

    auto method = planner_->getMethod("no_pre");
    WorldState empty;
    EXPECT_TRUE(planner_->checkPreconditions(*method, empty));
}

// ═══════════════════════════════════════════════════════════════════════
//  HTN Decomposition Tests
// ═══════════════════════════════════════════════════════════════════════

TEST_F(HtnPlannerTest, DecomposePrimitiveTask) {
    planner_->registerTask("compile", true, "build");

    WorldState state;
    auto result = planner_->decompose("compile", state);
    EXPECT_TRUE(result.success);
    ASSERT_EQ(result.primitive_tasks.size(), 1u);
    EXPECT_EQ(result.primitive_tasks[0], "compile");
}

TEST_F(HtnPlannerTest, DecomposeCompoundTask) {
    seedSimpleDomain();

    WorldState state;
    state.add("cmake_available");

    auto result = planner_->decompose("build_project", state);
    EXPECT_TRUE(result.success);
    ASSERT_EQ(result.primitive_tasks.size(), 2u);
    EXPECT_EQ(result.primitive_tasks[0], "configure_cmake");
    EXPECT_EQ(result.primitive_tasks[1], "compile");
    EXPECT_FALSE(result.methods_used.empty());
}

TEST_F(HtnPlannerTest, DecomposeNestedCompoundTask) {
    seedSimpleDomain();

    WorldState state;
    state.add("cmake_available");

    // build_and_test -> build_project (-> configure_cmake, compile), run_tests
    auto result = planner_->decompose("build_and_test", state);
    EXPECT_TRUE(result.success);
    ASSERT_EQ(result.primitive_tasks.size(), 3u);
    EXPECT_EQ(result.primitive_tasks[0], "configure_cmake");
    EXPECT_EQ(result.primitive_tasks[1], "compile");
    EXPECT_EQ(result.primitive_tasks[2], "run_tests");
}

TEST_F(HtnPlannerTest, DecomposeDeeplyNested) {
    seedSimpleDomain();

    WorldState state;
    state.add("cmake_available");

    // full_ci -> build_and_test (-> build_project (-> configure, compile), run_tests), lint
    auto result = planner_->decompose("full_ci", state);
    EXPECT_TRUE(result.success);
    ASSERT_EQ(result.primitive_tasks.size(), 4u);
    EXPECT_EQ(result.primitive_tasks[0], "configure_cmake");
    EXPECT_EQ(result.primitive_tasks[1], "compile");
    EXPECT_EQ(result.primitive_tasks[2], "run_tests");
    EXPECT_EQ(result.primitive_tasks[3], "lint");
}

TEST_F(HtnPlannerTest, DecomposeFailsWithoutPreconditions) {
    seedSimpleDomain();

    WorldState state;  // No cmake_available!
    auto result = planner_->decompose("build_project", state);
    EXPECT_FALSE(result.success);
}

TEST_F(HtnPlannerTest, DecomposeFailsWithoutMethods) {
    planner_->registerTask("unknown_task", false, "general");

    WorldState state;
    auto result = planner_->decompose("unknown_task", state);
    EXPECT_FALSE(result.success);
}

TEST_F(HtnPlannerTest, DecomposeUnknownTaskTreatedAsPrimitive) {
    // Unknown tasks (not registered) treated as primitive
    WorldState state;
    auto result = planner_->decompose("ad_hoc_step", state);
    EXPECT_TRUE(result.success);
    EXPECT_EQ(result.primitive_tasks.size(), 1u);
    EXPECT_EQ(result.primitive_tasks[0], "ad_hoc_step");
}

TEST_F(HtnPlannerTest, DecomposeSelectsBetterMethod) {
    planner_->registerTask("run_tests", true);
    planner_->registerTask("run_all_tests", true);
    planner_->registerTask("test_project", false);

    // Low-priority method
    planner_->registerMethod("test_project", "quick_test",
        R"([])", R"(["run_tests"])", R"(["some_tested"])", 3.0);

    // High-priority method (with precondition)
    planner_->registerMethod("test_project", "full_test",
        R"(["binary_built"])", R"(["run_all_tests"])", R"(["all_tested"])", 10.0);

    // Without precondition for full_test -> falls back to quick_test
    WorldState state1;
    auto r1 = planner_->decompose("test_project", state1);
    EXPECT_TRUE(r1.success);
    EXPECT_EQ(r1.primitive_tasks[0], "run_tests");

    // With precondition -> uses full_test
    WorldState state2;
    state2.add("binary_built");
    auto r2 = planner_->decompose("test_project", state2);
    EXPECT_TRUE(r2.success);
    EXPECT_EQ(r2.primitive_tasks[0], "run_all_tests");
}

// ═══════════════════════════════════════════════════════════════════════
//  Plan Management Tests
// ═══════════════════════════════════════════════════════════════════════

TEST_F(HtnPlannerTest, CreateAndGetPlan) {
    DecompositionResult decomp;
    decomp.success = true;
    decomp.primitive_tasks = {"step1", "step2", "step3"};
    decomp.methods_used = {"method_a"};

    int plan_id = planner_->createPlan("build everything", decomp);
    EXPECT_GT(plan_id, 0);

    auto plan = planner_->getPlan(plan_id);
    ASSERT_TRUE(plan.has_value());
    EXPECT_EQ(plan->goal, "build everything");
    EXPECT_EQ(plan->steps_total, 3);
    EXPECT_EQ(plan->steps_completed, 0);
    EXPECT_EQ(plan->status, "created");
}

TEST_F(HtnPlannerTest, AdvancePlan) {
    DecompositionResult decomp;
    decomp.success = true;
    decomp.primitive_tasks = {"step1", "step2"};

    int plan_id = planner_->createPlan("test", decomp);

    StepResult sr;
    sr.success = true;
    sr.step_name = "step1";

    planner_->advancePlan(plan_id, sr);
    auto plan = planner_->getPlan(plan_id);
    EXPECT_EQ(plan->steps_completed, 1);
    EXPECT_EQ(plan->status, "executing");

    sr.step_name = "step2";
    planner_->advancePlan(plan_id, sr);
    plan = planner_->getPlan(plan_id);
    EXPECT_EQ(plan->steps_completed, 2);
    EXPECT_EQ(plan->status, "success");
}

TEST_F(HtnPlannerTest, FailPlan) {
    DecompositionResult decomp;
    decomp.success = true;
    decomp.primitive_tasks = {"step1", "step2"};

    int plan_id = planner_->createPlan("test", decomp);
    planner_->failPlan(plan_id, "step1 threw an exception");

    auto plan = planner_->getPlan(plan_id);
    EXPECT_EQ(plan->status, "failed");
    EXPECT_EQ(plan->failure_reason, "step1 threw an exception");
    EXPECT_GT(plan->completed_at, 0);
}

TEST_F(HtnPlannerTest, GetActivePlans) {
    DecompositionResult d;
    d.success = true;
    d.primitive_tasks = {"s1"};

    int p1 = planner_->createPlan("active1", d);
    int p2 = planner_->createPlan("active2", d);
    int p3 = planner_->createPlan("done", d);
    planner_->completePlan(p3);

    auto active = planner_->getActivePlans();
    EXPECT_EQ(active.size(), 2u);
}

// ═══════════════════════════════════════════════════════════════════════
//  WorldState Tests
// ═══════════════════════════════════════════════════════════════════════

TEST_F(HtnPlannerTest, WorldStateOperations) {
    WorldState state;
    EXPECT_FALSE(state.holds("cmake_available"));

    state.add("cmake_available");
    EXPECT_TRUE(state.holds("cmake_available"));

    state.add("cmake_available");  // Idempotent
    EXPECT_EQ(state.predicates.size(), 1u);

    state.remove("cmake_available");
    EXPECT_FALSE(state.holds("cmake_available"));
}

// ═══════════════════════════════════════════════════════════════════════
//  JSON Array Parser Tests
// ═══════════════════════════════════════════════════════════════════════

TEST_F(HtnPlannerTest, ParseJsonArray) {
    auto r1 = HtnPlanner::parseJsonArray(R"(["a","b","c"])");
    ASSERT_EQ(r1.size(), 3u);
    EXPECT_EQ(r1[0], "a");
    EXPECT_EQ(r1[1], "b");
    EXPECT_EQ(r1[2], "c");

    auto r2 = HtnPlanner::parseJsonArray("[]");
    EXPECT_TRUE(r2.empty());

    auto r3 = HtnPlanner::parseJsonArray(R"(["single"])");
    ASSERT_EQ(r3.size(), 1u);
    EXPECT_EQ(r3[0], "single");
}

// ═══════════════════════════════════════════════════════════════════════
//  Domain Seeding Tests
// ═══════════════════════════════════════════════════════════════════════

TEST_F(HtnPlannerTest, SeedDevelopmentDomain) {
    planner_->seedDevelopmentDomain();
    EXPECT_GT(planner_->taskCount(), 15);
    EXPECT_GT(planner_->methodCount(), 8);

    // Verify a known compound task decomposes
    WorldState state;
    state.add("cmake_available");

    auto result = planner_->decompose("build_and_test", state);
    EXPECT_TRUE(result.success);
    EXPECT_GE(result.primitive_tasks.size(), 3u);  // configure + compile + tests
}

TEST_F(HtnPlannerTest, SeedIdempotent) {
    planner_->seedDevelopmentDomain();
    int tc1 = planner_->taskCount();
    int mc1 = planner_->methodCount();

    planner_->seedDevelopmentDomain();  // Call again
    EXPECT_EQ(planner_->taskCount(), tc1);
    EXPECT_EQ(planner_->methodCount(), mc1);
}

// ═══════════════════════════════════════════════════════════════════════
//  Integration: Full Workflow
// ═══════════════════════════════════════════════════════════════════════

TEST_F(HtnPlannerTest, FullWorkflow) {
    planner_->seedDevelopmentDomain();

    // 1. Plan
    WorldState state;
    state.add("cmake_available");
    auto decomp = planner_->decompose("full_ci", state);
    ASSERT_TRUE(decomp.success);

    // 2. Create plan
    int plan_id = planner_->createPlan("Full CI run", decomp);
    EXPECT_GT(plan_id, 0);

    // 3. Execute steps
    for (const auto& step : decomp.primitive_tasks) {
        StepResult sr;
        sr.success = true;
        sr.step_name = step;
        planner_->advancePlan(plan_id, sr);
    }

    // 4. Verify completion
    auto plan = planner_->getPlan(plan_id);
    EXPECT_EQ(plan->status, "success");
    EXPECT_GT(plan->completed_at, 0);

    // 5. Record method outcomes
    for (const auto& m : decomp.methods_used) {
        planner_->recordMethodOutcome(m, true);
    }
}

TEST_F(HtnPlannerTest, PlannerOpens) {
    EXPECT_TRUE(planner_->isOpen());
}

} // namespace
} // namespace wizard::index
