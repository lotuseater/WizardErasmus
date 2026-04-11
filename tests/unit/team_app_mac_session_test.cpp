#include <gtest/gtest.h>

#ifdef __APPLE__

#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <thread>

#include <nlohmann/json.hpp>

#include "team_app_mac/agent_process_mac.h"

namespace {

using json = nlohmann::json;

class ScopedEnvVar {
public:
    ScopedEnvVar(const char* name, std::string value)
        : name_(name) {
        const char* existing = std::getenv(name_);
        if (existing) {
            had_original_ = true;
            original_ = existing;
        }
        setenv(name_, value.c_str(), 1);
    }

    ~ScopedEnvVar() {
        if (had_original_) {
            setenv(name_, original_.c_str(), 1);
        } else {
            unsetenv(name_);
        }
    }

private:
    const char* name_ = nullptr;
    bool had_original_ = false;
    std::string original_;
};

std::filesystem::path uniqueTempDir(const std::string& prefix) {
    const auto base = std::filesystem::temp_directory_path();
    const auto stamp = std::to_string(
        std::chrono::steady_clock::now().time_since_epoch().count());
    const auto path = base / (prefix + "_" + stamp);
    std::filesystem::create_directories(path);
    return path;
}

std::vector<json> readJsonl(const std::filesystem::path& path) {
    std::vector<json> rows;
    std::ifstream input(path);
    std::string line;
    while (std::getline(input, line)) {
        if (line.empty()) {
            continue;
        }
        rows.push_back(json::parse(line));
    }
    return rows;
}

TEST(TeamAppMacSessionTest, QueuePromptStartsRestoredCodexSessionImmediately) {
    const auto repo_root = std::filesystem::weakly_canonical(
        std::filesystem::path(__FILE__)).parent_path().parent_path().parent_path();
    const auto temp_dir = uniqueTempDir("wizard_mac_session_test");
    const auto capture_path = temp_dir / "fake_codex_capture.jsonl";
    const auto state_path = temp_dir / "fake_codex_state.json";

    ScopedEnvVar capture_env("WIZARD_FAKE_CODEX_CAPTURE_PATH", capture_path.string());
    ScopedEnvVar state_env("WIZARD_FAKE_CODEX_STATE", state_path.string());
    ScopedEnvVar delay_env("WIZARD_FAKE_CODEX_DELAY_MS", "400");

    json launch_profile = {
        {"preset", "codex"},
        {"use_default", false},
        {"follow_default_launcher", false},
        {"command", "python \"" +
                        (repo_root / "src/team_app/fake_codex_exec.py").string() + "\""},
        {"args", ""},
        {"model", ""},
        {"reasoning_effort", ""},
        {"cwd", repo_root.string()},
        {"dangerous_mode", false},
        {"interactive_backend", "pty"},
    };
    json restored_state = {
        {"id", "erasmus"},
        {"role", "leader"},
        {"label", "Erasmus"},
        {"launch_profile", launch_profile},
        {"backend", "pty"},
        {"status", "running"},
        {"exit_code", 0},
        {"working_directory", repo_root.string()},
        {"session_thread_id", "restored-thread-123"},
        {"raw_output_buffer", "[Team App] restored transcript\n"},
        {"output_buffer", "[Team App] restored transcript\n"},
        {"queued_tasks", json::array()},
        {"current_run_task",
         {
             {"prompt", "restore placeholder prompt"},
             {"tag", "restore-placeholder"},
             {"resume_context", true},
         }},
        {"codex_exec_transport", true},
        {"stream_json_transport", false},
        {"stream_json_session_id", ""},
    };

    auto manager = team_app::mac::createSessionManager();
    auto opened = manager->restoreSession(restored_state);
    ASSERT_TRUE(opened.ok()) << opened.result.failure_detail;
    ASSERT_NE(opened.session, nullptr);
    EXPECT_FALSE(opened.session->hasLiveProcess());
    EXPECT_TRUE(opened.session->awaitingResponse());

    constexpr std::string_view kResumePrompt =
        "mac restored session resume marker";
    const auto queued = opened.session->queuePrompt(
        team_app::runtime::PromptRequest{
            std::string(kResumePrompt),
            "manual-resume",
            true,
            false,
        });
    ASSERT_TRUE(queued.ok()) << queued.failure_detail;
    EXPECT_TRUE(opened.session->hasLiveProcess())
        << "restored mac session accepted the prompt but never relaunched the runtime";

    std::optional<team_app::runtime::CompletedPrompt> completed;
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(10);
    while (std::chrono::steady_clock::now() < deadline) {
        manager->pollOutput([](team_app::runtime::Session&, const std::string&) {});
        if (auto item = opened.session->drainCompletedPrompt()) {
            completed = std::move(item);
            break;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
    }

    ASSERT_TRUE(completed.has_value()) << "restored mac session never produced a completion";
    EXPECT_EQ(completed->tag, "manual-resume");

    const auto rows = readJsonl(capture_path);
    ASSERT_FALSE(rows.empty()) << capture_path;
    bool saw_resume_prompt = false;
    for (const auto& row : rows) {
        if (row.value("prompt", std::string{}) == kResumePrompt) {
            saw_resume_prompt = true;
            break;
        }
    }
    EXPECT_TRUE(saw_resume_prompt) << capture_path;

    manager->killAll();
    std::filesystem::remove_all(temp_dir);
}

} // namespace

#else

TEST(TeamAppMacSessionTest, SkippedOnNonApple) {
    GTEST_SKIP() << "mac session restore coverage only runs on Apple builds";
}

#endif
