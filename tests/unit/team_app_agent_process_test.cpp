#include <gtest/gtest.h>

#ifdef _WIN32

#define private public
#include "team_app/agent_process.h"
#undef private

#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <string>
#include <thread>

namespace {

std::filesystem::path repoRootForAgentProcessTest() {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_TEST_REPO_ROOT")) {
        return std::filesystem::path(env);
    }
    std::filesystem::path cwd = std::filesystem::current_path();
    if (std::filesystem::exists(cwd / "src" / "team_app" / "fake_codex_exec.py")) {
        return cwd;
    }
    if (std::filesystem::exists(cwd.parent_path() / "src" / "team_app" / "fake_codex_exec.py")) {
        return cwd.parent_path();
    }
    return cwd;
}

class ScopedEnvVar {
public:
    ScopedEnvVar(const char* name, const char* value) : name_(name) {
        if (const char* old = std::getenv(name)) {
            had_old_ = true;
            old_ = old;
        }
        SetEnvironmentVariableA(name_.c_str(), value);
    }

    ~ScopedEnvVar() {
        SetEnvironmentVariableA(name_.c_str(), had_old_ ? old_.c_str() : nullptr);
    }

private:
    std::string name_;
    std::string old_;
    bool had_old_ = false;
};

} // namespace

TEST(TeamAppAgentProcessTest, FinalizeFinishedExecRunWithoutQueuedWorkMarksDone) {
    AgentProcess process;
    process.status = AgentStatus::Running;
    process.codexExecTransport_ = true;
    process.runFinished_ = true;

    EXPECT_FALSE(process.finalizeFinishedRun());
    EXPECT_EQ(process.status, AgentStatus::Done);
    EXPECT_TRUE(process.isDone());
    EXPECT_FALSE(process.hasFinishedRun());
}

TEST(TeamAppAgentProcessTest, RestoreStateRequeuesCurrentRunTaskForResume) {
    AgentProcess process;
    process.codexExecTransport_ = true;

    nlohmann::json state = {
        {"id", "worker-2"},
        {"role", "worker"},
        {"status", "running"},
        {"current_run_task",
         {
             {"prompt", "continue this task"},
             {"tag", "worker-2-task-5"},
             {"resume_context", true},
         }},
    };

    ASSERT_TRUE(process.restoreState(state));
    ASSERT_FALSE(process.currentRunTask_.has_value());
    ASSERT_EQ(process.queuedTasks_.size(), 1u);
    EXPECT_EQ(process.queuedTasks_.front().tag, "worker-2-task-5");
    EXPECT_EQ(process.queuedTasks_.front().prompt, "continue this task");
}

TEST(TeamAppAgentProcessTest, CodexTurnCompletedQueuesPromptBeforeProcessExit) {
    const std::filesystem::path root = repoRootForAgentProcessTest();
    const std::filesystem::path fake_codex = root / "src" / "team_app" / "fake_codex_exec.py";
    if (!std::filesystem::exists(fake_codex)) {
        GTEST_SKIP() << "fake_codex_exec.py missing: " << fake_codex;
    }

    ScopedEnvVar post_turn_delay("WIZARD_FAKE_CODEX_POST_TURN_DELAY_MS", "3000");

    AgentProcess process;
    process.id = "erasmus";
    process.role = "leader";

    LaunchProfile profile;
    profile.preset = LaunchPreset::Codex;
    profile.command = "python \"" + fake_codex.string() + "\"";
    profile.interactive_backend = SessionBackend::ConPty;

    ASSERT_TRUE(process.spawn(profile, "", root.string()));
    ASSERT_TRUE(process.usesCodexExecTransport());
    ASSERT_TRUE(process.queuePrompt("Finish this small test prompt.", "erasmus-plan", false));

    std::optional<CompletedPrompt> completed;
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(2);
    while (std::chrono::steady_clock::now() < deadline) {
        if (auto item = process.drainCompletedPrompt()) {
            completed = std::move(item);
            break;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(25));
    }

    EXPECT_FALSE(process.hasFinishedRun());
    process.kill();
    ASSERT_TRUE(completed.has_value());
    EXPECT_EQ(completed->tag, "erasmus-plan");
    EXPECT_NE(completed->response.find("Completed the requested step"), std::string::npos);
    EXPECT_FALSE(process.activeTask_.has_value());
    EXPECT_FALSE(process.currentRunTask_.has_value());
    EXPECT_EQ(process.status, AgentStatus::Running);
}

TEST(TeamAppAgentProcessTest, GeminiEmptySessionQueuesTaggedPromptAsOneShotRun) {
    const std::filesystem::path root = repoRootForAgentProcessTest();
    const std::filesystem::path fake_gemini = root / "src" / "team_app" / "fake_gemini_headless.py";
    if (!std::filesystem::exists(fake_gemini)) {
        GTEST_SKIP() << "fake_gemini_headless.py missing: " << fake_gemini;
    }

    AgentProcess process;
    process.id = "erasmus";
    process.role = "leader";

    LaunchProfile profile;
    profile.preset = LaunchPreset::Gemini;
    profile.command = "python \"" + fake_gemini.string() + "\"";
    profile.model = "flash";
    profile.interactive_backend = SessionBackend::LegacyPipe;

    ASSERT_TRUE(process.spawn(profile, "", root.string()));
    EXPECT_EQ(process.hProcess, nullptr);

    ASSERT_TRUE(process.queuePrompt("Say hi.", "erasmus-plan", true));

    std::optional<CompletedPrompt> completed;
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(20);
    while (std::chrono::steady_clock::now() < deadline) {
        if (auto item = process.drainCompletedPrompt()) {
            completed = std::move(item);
            break;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
    }
    process.kill();

    ASSERT_TRUE(completed.has_value());
    EXPECT_EQ(completed->tag, "erasmus-plan");
    EXPECT_NE(completed->response.find("Erana suggestion"), std::string::npos);
}

#else

TEST(TeamAppAgentProcessTest, SkippedOnNonWindows) {
    GTEST_SKIP() << "Windows-only agent process coverage";
}

#endif
