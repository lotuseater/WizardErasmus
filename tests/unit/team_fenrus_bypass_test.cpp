// Phase G G5 — unit tests for the Fenrus plan-review bypass predicates.
// Exercises team_app::isFenrusBypassEnabled() and isPlanStructurallyValid().
// Controller-level integration is exercised separately via the historical-
// plan replay harness; these tests just lock the predicates.

#include <gtest/gtest.h>

#include "team_app/team_prompt_builder.h"

#include <cstdlib>

namespace {

#ifdef _WIN32
inline void set_env(const char* k, const char* v) { _putenv_s(k, v ? v : ""); }
#else
inline void set_env(const char* k, const char* v) {
    if (v) ::setenv(k, v, 1); else ::unsetenv(k);
}
#endif

class FenrusBypassEnvTest : public ::testing::Test {
protected:
    void TearDown() override { set_env("WIZARD_TEAM_APP_FENRUS_BYPASS", ""); }
};

std::string contextContract(const std::string& area = "src/team_app") {
    return
        "CONTEXT_AREA: " + area + "\n"
        "DO_NOT_INSPECT: build artifacts and unrelated generated files.\n"
        "FIRST_READS: rg for the owned symbol, then the smallest matching file slice.\n"
        "TOOL_HINTS: rg and the focused unit test named by the worker.\n"
        "TOKEN_TIP: read only matched symbol neighborhoods before editing.\n"
        "VERIFICATION: run the focused test or artifact check for this lane.\n";
}

TEST_F(FenrusBypassEnvTest, EnabledOnlyWhenEnvIsExactlyOne) {
    set_env("WIZARD_TEAM_APP_FENRUS_BYPASS", "");
    EXPECT_FALSE(team_app::isFenrusBypassEnabled());

    set_env("WIZARD_TEAM_APP_FENRUS_BYPASS", "0");
    EXPECT_FALSE(team_app::isFenrusBypassEnabled());

    set_env("WIZARD_TEAM_APP_FENRUS_BYPASS", "true");
    EXPECT_FALSE(team_app::isFenrusBypassEnabled());

    set_env("WIZARD_TEAM_APP_FENRUS_BYPASS", "1");
    EXPECT_TRUE(team_app::isFenrusBypassEnabled());

    // Trailing whitespace tolerated.
    set_env("WIZARD_TEAM_APP_FENRUS_BYPASS", "1\r\n");
    EXPECT_TRUE(team_app::isFenrusBypassEnabled());
}

TEST(FenrusBypassPredicate, EmptyPlanRejected) {
    EXPECT_FALSE(team_app::isPlanStructurallyValid(""));
}

TEST(FenrusBypassPredicate, ValidSingleWorkerPlanAccepted) {
    const std::string plan =
        "Plan summary: tighten the build script.\n"
        "WORKER_COUNT: 1\n"
        "Worker 1: edit the cmake guard, run smart_build.\n" +
        contextContract("scripts/safe_cmake_build.py and tests/python/safe_cmake_build_test.py");
    EXPECT_TRUE(team_app::isPlanStructurallyValid(plan));
}

TEST(FenrusBypassPredicate, ValidThreeWorkerPlanAccepted) {
    const std::string plan =
        "WORKER_COUNT: 3\n"
        "Worker 1: do A\n" +
        contextContract("src/a.cpp") +
        "Worker 2: do B\n" +
        contextContract("src/b.cpp") +
        "Worker 3: do C\n" +
        contextContract("tests/test_c.cpp");
    EXPECT_TRUE(team_app::isPlanStructurallyValid(plan));
}

TEST(FenrusBypassPredicate, AlternateWorkerDashOneNotation) {
    const std::string plan =
        "WORKER_COUNT: 1\n"
        "Worker-1: do A\n" +
        contextContract("src/a.cpp");
    EXPECT_TRUE(team_app::isPlanStructurallyValid(plan));
}

TEST(FenrusBypassPredicate, MissingContextContractRejected) {
    const std::string plan =
        "WORKER_COUNT: 1\n"
        "Worker 1: edit the cmake guard, run smart_build.\n";
    EXPECT_FALSE(team_app::isPlanStructurallyValid(plan));
}

TEST(FenrusBypassPredicate, BroadContextContractRejected) {
    const std::string plan =
        "WORKER_COUNT: 1\n"
        "Worker 1: edit the cmake guard.\n" +
        contextContract("whole repo");
    EXPECT_FALSE(team_app::isPlanStructurallyValid(plan));
}

TEST(FenrusBypassPredicate, MissingWorkerCountRejected) {
    const std::string plan =
        "Worker 1: do A\n"
        "Worker 2: do B\n";
    EXPECT_FALSE(team_app::isPlanStructurallyValid(plan));
}

TEST(FenrusBypassPredicate, MissingWorkerSectionRejected) {
    const std::string plan = "WORKER_COUNT: 2\nNo worker entries here.\n";
    EXPECT_FALSE(team_app::isPlanStructurallyValid(plan));
}

TEST(FenrusBypassPredicate, WorkerCountPlaceholderRejected) {
    // Erasmus sometimes leaves the planning template's literal placeholder
    // (`<1-7>`) in a draft response. Don't bypass on that.
    const std::string plan =
        "WORKER_COUNT: <1-7>\n"
        "Worker 1: TBD\n";
    EXPECT_FALSE(team_app::isPlanStructurallyValid(plan));
}

TEST(FenrusBypassPredicate, WorkerCountOutOfRangeRejected) {
    EXPECT_FALSE(team_app::isPlanStructurallyValid("WORKER_COUNT: 0\nWorker 1: x\n"));
    EXPECT_FALSE(team_app::isPlanStructurallyValid("WORKER_COUNT: 8\nWorker 1: x\n"));
    EXPECT_FALSE(team_app::isPlanStructurallyValid("WORKER_COUNT: 99\nWorker 1: x\n"));
}

TEST(FenrusBypassPredicate, UnresolvedTodoMarkersRejected) {
    const std::string plan =
        "WORKER_COUNT: 1\n"
        "Worker 1: TODO: figure out how to test this.\n";
    EXPECT_FALSE(team_app::isPlanStructurallyValid(plan));
}

TEST(FenrusBypassPredicate, UnresolvedFixmeMarkersRejected) {
    const std::string plan =
        "WORKER_COUNT: 1\n"
        "Worker 1: edit foo. FIXME: deadline tight.\n";
    EXPECT_FALSE(team_app::isPlanStructurallyValid(plan));
}

TEST(FenrusBypassPredicate, NonNumericWorkerCountRejected) {
    const std::string plan =
        "WORKER_COUNT: many\n"
        "Worker 1: do A\n";
    EXPECT_FALSE(team_app::isPlanStructurallyValid(plan));
}

}  // namespace
