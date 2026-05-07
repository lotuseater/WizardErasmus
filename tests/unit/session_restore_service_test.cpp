#include <gtest/gtest.h>

#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <optional>
#include <thread>

#include <nlohmann/json.hpp>

#include "team_app/platform_utils.h"
#include "team_app/session_restore_service.h"
#include "team_app/terminal_buffer.h"
#include "team_app/app_window_followup_internal.h"

namespace {

using json = nlohmann::json;

void setEnvForTest(const char* name, const std::string& value) {
#ifdef _WIN32
    _putenv_s(name, value.c_str());
#else
    ::setenv(name, value.c_str(), 1);
#endif
}

void unsetEnvForTest(const char* name) {
#ifdef _WIN32
    _putenv_s(name, "");
#else
    ::unsetenv(name);
#endif
}

json readJsonFileForTest(const std::filesystem::path& path) {
    std::ifstream input(path, std::ios::binary);
    EXPECT_TRUE(input.is_open()) << path.string();
    return json::parse(
        std::string((std::istreambuf_iterator<char>(input)),
                    std::istreambuf_iterator<char>()));
}

LaunchPreset presetFromName(std::string value) {
    value = team_app::toLowerCopy(team_app::trimCopy(std::move(value)));
    if (value == "codex") {
        return LaunchPreset::Codex;
    }
    if (value == "claude-legacy" || value == "claude") {
        return LaunchPreset::ClaudeLegacy;
    }
    if (value == "custom-legacy" || value == "custom") {
        return LaunchPreset::CustomLegacy;
    }
    if (value == "gemini") {
        return LaunchPreset::Gemini;
    }
    return LaunchPreset::ClaudeCode;
}

SessionBackend backendFromName(std::string value) {
    value = team_app::toLowerCopy(team_app::trimCopy(std::move(value)));
    if (value == "stream_json") {
        return SessionBackend::StreamJson;
    }
    if (value == "pty") {
        return SessionBackend::ConPty;
    }
    return SessionBackend::LegacyPipe;
}

LaunchProfile launchProfileFromJsonForTest(const json& payload) {
    LaunchProfile profile;
    profile.preset = presetFromName(payload.value("preset", std::string{"claude-code"}));
    profile.use_default = payload.value("use_default", true);
    profile.follow_default_launcher =
        payload.value("follow_default_launcher", false);
    profile.command = payload.value("command", std::string{});
    profile.args = payload.value("args", std::string{});
    profile.model = payload.value("model", std::string{});
    profile.reasoning_effort = payload.value("reasoning_effort", std::string{});
    profile.cwd = payload.value("cwd", std::string{});
    profile.dangerous_mode = payload.value("dangerous_mode", true);
    profile.interactive_backend =
        backendFromName(payload.value("interactive_backend", std::string{"pty"}));
    return profile;
}

class EmptyHost final : public team_app::runtime::Host {
public:
    [[nodiscard]] team_app::runtime::SessionOpenResult createSession(
        const team_app::runtime::SessionCreateRequest&) override {
        return {nullptr, team_app::runtime::OperationResult::failure("unused")};
    }

    [[nodiscard]] team_app::runtime::SessionOpenResult restoreSession(
        const nlohmann::json&) override {
        return {nullptr, team_app::runtime::OperationResult::failure("unused")};
    }

    [[nodiscard]] team_app::runtime::Session* findSession(std::string_view) override {
        return nullptr;
    }

    [[nodiscard]] team_app::runtime::Session* findLatestSessionByPrefix(
        std::string_view) override {
        return nullptr;
    }

    [[nodiscard]] std::vector<team_app::runtime::Session*> allSessions() override {
        return {};
    }

    void pollOutput(const team_app::runtime::OutputCallback&) override {}
    void killAll() override {}
    void clearAll() override {}
};

class TestSession final : public team_app::runtime::Session {
public:
    explicit TestSession(team_app::runtime::SessionSnapshot snapshot)
        : snapshot_(std::move(snapshot)), buffer_(80, 25) {}

    [[nodiscard]] std::string_view id() const override { return snapshot_.id; }
    [[nodiscard]] std::string_view role() const override { return snapshot_.role; }
    [[nodiscard]] const std::wstring& label() const override { return snapshot_.label; }
    [[nodiscard]] const team_app::runtime::LaunchProfile& launchProfile() const override {
        return snapshot_.launch_profile;
    }
    [[nodiscard]] team_app::runtime::SessionTransport transport() const override {
        return snapshot_.transport;
    }
    [[nodiscard]] team_app::runtime::SessionStatus status() const override {
        return snapshot_.status;
    }
    [[nodiscard]] std::uint32_t exitCode() const override { return snapshot_.exit_code; }
    [[nodiscard]] bool isDone() const override {
        return snapshot_.status == team_app::runtime::SessionStatus::Done ||
               snapshot_.status == team_app::runtime::SessionStatus::Error;
    }
      [[nodiscard]] bool awaitingResponse() const override { return snapshot_.awaiting_response; }
      [[nodiscard]] bool hasFinishedRun() const override { return snapshot_.has_finished_run; }
      [[nodiscard]] bool completionHandled() const override { return snapshot_.completion_handled; }
      [[nodiscard]] bool hasLiveProcess() const override { return snapshot_.has_live_process; }
      [[nodiscard]] bool hasActiveOrQueuedTurn() const override {
          return snapshot_.awaiting_response
              || snapshot_.server_turn_started
              || !snapshot_.queued_turns.empty()
              || snapshot_.current_run_turn.has_value();
      }
      [[nodiscard]] bool serverTurnStarted() const override { return snapshot_.server_turn_started; }
      [[nodiscard]] std::string providerName() const override { return "test"; }
    [[nodiscard]] std::uint64_t runDurationMs() const override { return 0; }
    [[nodiscard]] std::uint64_t idleDurationMs() const override { return 0; }
    [[nodiscard]] std::uint64_t serverWaitDurationMs() const override { return 0; }
    [[nodiscard]] double sampleCpuUsagePercent() const override { return 0.0; }
    [[nodiscard]] std::string activeTaskTag() const override { return {}; }

    [[nodiscard]] team_app::TerminalBuffer* terminalBuffer() override { return &buffer_; }
    [[nodiscard]] const team_app::TerminalBuffer* terminalBuffer() const override {
        return &buffer_;
    }

    [[nodiscard]] team_app::runtime::OperationResult queuePrompt(
        const team_app::runtime::PromptRequest&) override {
        return team_app::runtime::OperationResult::failure("unused");
    }
    [[nodiscard]] team_app::runtime::OperationResult sendInput(
        std::string_view,
        bool) override {
        return team_app::runtime::OperationResult::failure("unused");
    }
    [[nodiscard]] team_app::runtime::OperationResult resizeTerminal(int, int) override {
        return team_app::runtime::OperationResult::failure("unused");
    }
    [[nodiscard]] team_app::runtime::OperationResult interruptActiveRun(
        std::string_view,
        bool) override {
        return team_app::runtime::OperationResult::failure("unused");
    }
    [[nodiscard]] team_app::runtime::OperationResult abortStalledRun(std::string_view) override {
        return team_app::runtime::OperationResult::failure("unused");
    }
    [[nodiscard]] team_app::runtime::OperationResult applyLaunchProfile(
        const team_app::runtime::LaunchProfile&) override {
        return team_app::runtime::OperationResult::failure("unused");
    }

    [[nodiscard]] std::string drainOutput() override { return {}; }
    [[nodiscard]] std::optional<team_app::runtime::CompletedPrompt> drainCompletedPrompt() override {
        return std::nullopt;
    }
    [[nodiscard]] std::optional<team_app::runtime::FailedTurn> failureState() const override {
        return std::nullopt;
    }
    void clearFailureState() override {}
    [[nodiscard]] bool finalizeFinishedRun() override { return true; }
    [[nodiscard]] bool resumeRestoredQueue() override { return true; }
    void markCompletionHandled(bool handled) override { snapshot_.completion_handled = handled; }
    void markStatus(team_app::runtime::SessionStatus status) override { snapshot_.status = status; }

    [[nodiscard]] team_app::runtime::SessionSnapshot snapshot() const override {
        return snapshot_;
    }
    [[nodiscard]] nlohmann::json snapshotState() const override {
        json state = {
            {"id", snapshot_.id},
            {"output_buffer", snapshot_.output_buffer},
            {"raw_output_buffer", snapshot_.raw_output_buffer},
        };
        if (!snapshot_.queued_turns.empty()) {
            json queued = json::array();
            for (const auto& turn : snapshot_.queued_turns) {
                queued.push_back({
                    {"prompt", turn.prompt},
                    {"tag", turn.tag},
                });
            }
            state["queued_tasks"] = std::move(queued);
        }
        if (snapshot_.current_run_turn.has_value()) {
            state["current_run_task"] = {
                {"prompt", snapshot_.current_run_turn->prompt},
                {"tag", snapshot_.current_run_turn->tag},
            };
        }
        if (snapshot_.failed_turn.has_value()) {
            state["failed_run"] = {
                {"prompt", snapshot_.failed_turn->prompt},
                {"tag", snapshot_.failed_turn->tag},
                {"detail", snapshot_.failed_turn->detail},
                {"exit_code", snapshot_.failed_turn->exit_code},
                {"likely_transient", snapshot_.failed_turn->likely_transient},
            };
        }
        return state;
    }

private:
    team_app::runtime::SessionSnapshot snapshot_;
    team_app::TerminalBuffer buffer_;
};

class MutableHost final : public team_app::runtime::Host {
public:
    TestSession& add(team_app::runtime::SessionSnapshot snapshot) {
        sessions_.push_back(std::make_unique<TestSession>(std::move(snapshot)));
        return *sessions_.back();
    }

    [[nodiscard]] team_app::runtime::SessionOpenResult createSession(
        const team_app::runtime::SessionCreateRequest&) override {
        return {nullptr, team_app::runtime::OperationResult::failure("unused")};
    }

    [[nodiscard]] team_app::runtime::SessionOpenResult restoreSession(
        const nlohmann::json&) override {
        return {nullptr, team_app::runtime::OperationResult::failure("unused")};
    }

    [[nodiscard]] team_app::runtime::Session* findSession(std::string_view id) override {
        for (auto& session : sessions_) {
            if (session->id() == id) {
                return session.get();
            }
        }
        return nullptr;
    }

    [[nodiscard]] team_app::runtime::Session* findLatestSessionByPrefix(
        std::string_view prefix) override {
        for (auto it = sessions_.rbegin(); it != sessions_.rend(); ++it) {
            if (team_app::startsWith(std::string((*it)->id()), std::string(prefix))) {
                return it->get();
            }
        }
        return nullptr;
    }

    [[nodiscard]] std::vector<team_app::runtime::Session*> allSessions() override {
        std::vector<team_app::runtime::Session*> out;
        out.reserve(sessions_.size());
        for (auto& session : sessions_) {
            out.push_back(session.get());
        }
        return out;
    }

    void pollOutput(const team_app::runtime::OutputCallback&) override {}
    void killAll() override {}
    void clearAll() override { sessions_.clear(); }

private:
    std::vector<std::unique_ptr<TestSession>> sessions_;
};

std::filesystem::path uniqueTempDir(const char* stem) {
    const auto now = std::chrono::steady_clock::now().time_since_epoch().count();
    auto path = std::filesystem::temp_directory_path() /
        (std::string(stem) + "_" + std::to_string(static_cast<long long>(now)));
    std::filesystem::create_directories(path);
    return path;
}

class ScopedEnvVar {
public:
    ScopedEnvVar(const char* name, std::string value)
        : name_(name) {
        if (const char* existing = std::getenv(name_)) {
            original_ = existing;
        }
        setEnvForTest(name_, value);
    }

    ~ScopedEnvVar() {
        if (original_) {
            setEnvForTest(name_, *original_);
        } else {
            unsetEnvForTest(name_);
        }
    }

private:
    const char* name_;
    std::optional<std::string> original_;
};

TEST(SessionRestoreServiceTest, LoadRestoreStateParsesPayloadAndPreservesRestoreMetadata) {
    const auto dir = uniqueTempDir("wizard_session_restore_service");
    const auto state_path = dir / "session_restore.json";

    const json payload = {
        {"session_id", "sess-restore"},
        {"current_task", "Fix the mac workflow"},
        {"target_project_path", "C:/repo/team"},
        {"team_mode", "full"},
        {"phase", "planning"},
        {"session_title", "Saved Session"},
        {"current_tab", 2},
        {"selected_agent_id", "erasmus"},
        {"selected_terminal_agent_id", "worker-1"},
        {"terminal_show_low_signal", true},
        {"default_profile",
         {
             {"preset", "codex"},
             {"interactive_backend", "stream_json"},
             {"dangerous_mode", false},
         }},
        {"agent_overrides",
         {
             {"fenrus",
              {
                  {"preset", "claude-code"},
                  {"interactive_backend", "pty"},
                  {"use_default", false},
              }},
         }},
        {"fenrus_launcher_selection", "codex"},
        {"fenrus_launcher_follows_shared_profile", true},
        {"tree_agents",
         json::array({
             {
                 {"id", "erasmus"},
                 {"label", "Erasmus"},
                 {"role", "leader"},
                 {"status", "working"},
                 {"children", json::array()},
             },
         })},
        {"chat_lines",
         json::array({
             {
                 {"sender", "System"},
                 {"text", "restored"},
                 {"color", 7u},
                 {"plan_related", false},
             },
         })},
        {"current_session_chat_start_index", 99},
        {"pending_agent_resumes",
         {
             {"erasmus",
              {
                  {"prompt", "resume this"},
                  {"tag", "resume-tag"},
                  {"detail", "error: unexpected argument\\nUsage: codex exec"},
                  {"automatic_retry", false},
              }},
             {"worker-1",
              {
                  {"prompt", "retry worker"},
                  {"tag", "worker-tag"},
                  {"detail", "FATAL ERROR: Zone Allocation failed - process out of memory"},
                  {"automatic_retry", false},
              }},
         }},
        {"processes",
         json::array({
             {
                 {"id", "erasmus"},
                 {"role", "leader"},
                 {"current_run_task",
                  {
                      {"prompt", "continue"},
                      {"tag", "plan"},
                  }},
             },
         })},
        {"shutdown_state", "clean"},
        {"chat_input", "chat text"},
        {"terminal_input", "terminal text"},
    };

    std::ofstream output(state_path, std::ios::binary);
    output << payload.dump();
    output.close();

    team_app::SessionRestoreService service;
    const auto restored = service.loadRestoreState({
        .state_path = state_path,
        .fallback_session_id = "fallback-session",
        .current_tick_ms = 1234,
        .erana_enabled = true,
        .derive_session_title =
            [](const std::string&, const std::string&) {
                return std::string("Derived Session");
            },
        .launch_profile_from_json = launchProfileFromJsonForTest,
        .is_recoverable_failed_turn =
            [](std::string_view detail) {
                return team_app::looksLikeRecoverableCliExecFailure(detail);
            },
    });

    ASSERT_TRUE(restored.has_value());
    EXPECT_EQ(restored->restored_shutdown_state, "clean");
    EXPECT_EQ(restored->wf.session_id, "fallback-session");
    EXPECT_EQ(restored->wf.session_title, "Saved Session");
    EXPECT_EQ(restored->wf.phase, team_app::Phase::Planning);
    EXPECT_EQ(restored->current_tab, 2);
    EXPECT_EQ(restored->selected_agent_id, "erasmus");
    EXPECT_EQ(restored->selected_terminal_agent_id, "worker-1");
    EXPECT_TRUE(restored->terminal_show_low_signal);
    EXPECT_EQ(restored->current_session_chat_start_index, 1u);
    ASSERT_EQ(restored->wf.chat_lines.size(), 1u);
    EXPECT_EQ(restored->wf.chat_lines.front().text, L"restored");
    ASSERT_TRUE(team_app::findTreeAgent(restored->wf.tree_agents, team_app::kEranaId));
    ASSERT_TRUE(restored->wf.pending_agent_resumes.contains("erasmus"));
    EXPECT_TRUE(restored->wf.pending_agent_resumes.at("erasmus").automatic_retry);
    EXPECT_EQ(restored->wf.pending_agent_resumes.at("erasmus").queued_tick, 1234u);
    ASSERT_TRUE(restored->wf.pending_agent_resumes.contains("worker-1"));
    EXPECT_TRUE(restored->wf.pending_agent_resumes.at("worker-1").automatic_retry);
    ASSERT_TRUE(restored->fenrus_launcher_override.has_value());
    EXPECT_EQ(restored->fenrus_launcher_override.value(), LaunchPreset::Codex);
    EXPECT_TRUE(restored->fenrus_launcher_follows_shared_profile);
    EXPECT_EQ(restored->default_profile.preset, LaunchPreset::Codex);
    EXPECT_EQ(restored->default_profile.interactive_backend, SessionBackend::StreamJson);
    EXPECT_EQ(restored->chat_input_text, "chat text");
    EXPECT_EQ(restored->terminal_input_text, "terminal text");
    ASSERT_EQ(restored->session_states.size(), 1u);
}

TEST(SessionRestoreServiceTest, LoadRestoreStateKeepsProviderCapacityPauseManual) {
    const auto temp_root = std::filesystem::temp_directory_path() / "wizard_restore_capacity_pause";
    std::filesystem::remove_all(temp_root);
    std::filesystem::create_directories(temp_root);
    const auto state_path = temp_root / "session_restore.json";

    const nlohmann::json payload = {
        {"version", 1},
        {"session_id", "sess-capacity"},
        {"current_task", "Resume the blocked launcher-switch task."},
        {"team_mode", "full"},
        {"phase", "execution"},
        {"session_title", "Capacity Pause"},
        {"pending_agent_resumes",
         {
             {"erasmus",
             {
                  {"prompt", "continue"},
                  {"tag", "manual-followup-erasmus-restored"},
                  {"detail", "You've hit your limit · switch launchers to continue."},
                  {"automatic_retry", true},
              }},
         }},
    };

    std::ofstream output(state_path, std::ios::binary);
    output << payload.dump();
    output.close();

    team_app::SessionRestoreService service;
    const auto restored = service.loadRestoreState({
        .state_path = state_path,
        .fallback_session_id = "fallback-session",
        .current_tick_ms = 2222,
        .erana_enabled = true,
        .derive_session_title =
            [](const std::string&, const std::string&) {
                return std::string("Capacity Pause");
            },
        .launch_profile_from_json = launchProfileFromJsonForTest,
        .is_recoverable_failed_turn =
            [](std::string_view detail) {
                return team_app::shouldAutoRetryRecoverableCliExecFailure(detail);
            },
    });

    ASSERT_TRUE(restored.has_value());
    ASSERT_TRUE(restored->wf.pending_agent_resumes.contains("erasmus"));
    EXPECT_FALSE(restored->wf.pending_agent_resumes.at("erasmus").automatic_retry);
    EXPECT_EQ(restored->wf.pending_agent_resumes.at("erasmus").queued_tick, 2222u);
}

TEST(SessionRestoreServiceTest, LoadRestoreStateResetsExhaustedRetryStateOnRestart) {
    // Prior session exhausted automatic retries and wrote automatic_retry=false
    // plus a non-zero resume_attempts. A restart is an implicit "try again"
    // from the user, so the restore should reset that bookkeeping — otherwise
    // the periodic resume tick never pokes the agent and the user has to type
    // "go on" by hand for every restored paused agent.
    const auto temp_root = std::filesystem::temp_directory_path() /
                           "wizard_restore_reset_exhausted";
    std::filesystem::remove_all(temp_root);
    std::filesystem::create_directories(temp_root);
    const auto state_path = temp_root / "session_restore.json";

    const nlohmann::json payload = {
        {"version", 1},
        {"session_id", "sess-exhausted"},
        {"pending_agent_resumes",
         {
             {"worker-1",
              {
                  {"prompt", "pick up where you left off"},
                  {"tag", "worker-tag"},
                  {"detail",
                   "Launcher refused to start. Automatic retry exhausted after 3 attempts; "
                   "waiting for manual resume or leader redirection."},
                  {"automatic_retry", false},
                  {"resume_attempts", 3},
              }},
         }},
    };

    std::ofstream output(state_path, std::ios::binary);
    output << payload.dump();
    output.close();

    team_app::SessionRestoreService service;
    const auto restored = service.loadRestoreState({
        .state_path = state_path,
        .fallback_session_id = "fallback-session",
        .current_tick_ms = 9999,
        .erana_enabled = true,
        .derive_session_title =
            [](const std::string&, const std::string&) {
                return std::string("Exhausted Retry");
            },
        .launch_profile_from_json = launchProfileFromJsonForTest,
        .is_recoverable_failed_turn =
            [](std::string_view) { return false; },  // prove reset doesn't depend on the classifier
    });

    ASSERT_TRUE(restored.has_value());
    ASSERT_TRUE(restored->wf.pending_agent_resumes.contains("worker-1"));
    const auto& resume = restored->wf.pending_agent_resumes.at("worker-1");
    EXPECT_TRUE(resume.automatic_retry);
    EXPECT_EQ(resume.resume_attempts, 0);
    EXPECT_EQ(resume.next_retry_tick, 0u);
}

TEST(SessionRestoreServiceTest, LoadRestoreStateDropsCrossProjectPendingResumesAndRuntimeSessions) {
    const auto dir = uniqueTempDir("wizard_restore_cross_project_sanitize");
    const auto state_path = dir / "session_restore.json";

    const json payload = {
        {"session_id", "restore-cross-project"},
        {"current_task", "see C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown"},
        {"target_project_path", "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown"},
        {"phase", "execution"},
        {"team_mode", "full"},
        {"tree_agents", json::array({
            {{"id", "erasmus"},
             {"label", "Erasmus"},
             {"role", "leader"},
             {"status", "supervising"},
             {"children", json::array({
                 {{"id", "worker-1"},
                  {"label", "Worker 1"},
                  {"role", "worker"},
                  {"status", "working"},
                  {"children", json::array()}}
             })}},
            {{"id", "fenrus"},
             {"label", "Fenrus"},
             {"role", "leader"},
             {"status", "supervising"},
             {"children", json::array()}}
        })},
        {"pending_agent_resumes", {
            {"worker-1", {
                {"prompt",
                 "Project path: C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\nDo Serial work"},
                {"tag", "worker-1-task-1"}
            }},
            {"worker-2", {
                {"prompt",
                 "Project path: C:\\Users\\Oleh\\Documents\\GitHub\\SlavaTask\nDo Slava work"},
                {"tag", "worker-2-task-1"}
            }}
        }},
        {"processes", json::array({
            {
                {"id", "worker-1-session"},
                {"role", "worker"},
                {"label", "Worker 1"},
                {"working_directory", "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown"},
                {"current_run_task", {
                    {"prompt",
                     "Project path: C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\nDo Serial worker work"},
                    {"tag", "worker-1-task-2"}
                }}
            },
            {
                {"id", "worker-2-session"},
                {"role", "worker"},
                {"label", "Worker 2"},
                {"working_directory", "C:\\Users\\Oleh\\Documents\\GitHub\\SlavaTask"},
                {"current_run_task", {
                    {"prompt",
                     "Project path: C:\\Users\\Oleh\\Documents\\GitHub\\SlavaTask\nDo Slava worker work"},
                    {"tag", "worker-2-task-2"}
                }}
            }
        })}
    };

    std::ofstream output(state_path, std::ios::binary);
    output << payload.dump();
    output.close();

    team_app::SessionRestoreService service;
    const auto restored = service.loadRestoreState({
        .state_path = state_path,
        .fallback_session_id = "fallback-session",
        .current_tick_ms = 1234,
        .derive_session_title =
            [](const std::string& task, const std::string&) {
                return task;
            },
        .launch_profile_from_json = launchProfileFromJsonForTest,
    });

    ASSERT_TRUE(restored.has_value());
    EXPECT_TRUE(restored->wf.pending_agent_resumes.contains("worker-1"));
    EXPECT_FALSE(restored->wf.pending_agent_resumes.contains("worker-2"));
    ASSERT_EQ(restored->session_states.size(), 1u);
    EXPECT_EQ(restored->session_states.front().value("working_directory", std::string{}),
              "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown");

    std::filesystem::remove_all(dir);
}

TEST(SessionRestoreServiceTest, LoadRestoreStateReclassifiesStaleRunningSnapshotAsAbrupt) {
    const auto dir = uniqueTempDir("wizard_session_restore_running");
    const auto state_path = dir / "session_restore.json";

    const json payload = {
        {"current_task", "Check restored runtime state"},
        {"shutdown_state", "running"},
        {"session_pid", 999999999u},
    };

    std::ofstream output(state_path, std::ios::binary);
    output << payload.dump();
    output.close();

    team_app::SessionRestoreService service;
    const auto restored = service.loadRestoreState({
        .state_path = state_path,
        .fallback_session_id = "fallback-session",
        .current_tick_ms = 55,
        .erana_enabled = false,
        .derive_session_title =
            [](const std::string& task, const std::string&) {
                return "Derived: " + task;
            },
        .launch_profile_from_json = launchProfileFromJsonForTest,
        .is_recoverable_failed_turn = nullptr,
    });

    ASSERT_TRUE(restored.has_value());
    EXPECT_EQ(restored->restored_shutdown_state, "abrupt");
    EXPECT_EQ(restored->wf.session_id, "fallback-session");
    EXPECT_EQ(restored->wf.session_title, "Derived: Check restored runtime state");
    EXPECT_EQ(restored->wf.last_activity_event, "restored");
}

TEST(SessionRestoreServiceTest, RefreshRecentRestoreEntriesReclassifiesStaleRunningIndexEntryAsAbrupt) {
    const auto dir = uniqueTempDir("wizard_session_restore_recent_stale_running");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto run_dir = dir / "runs" / "session";
    const auto state_path = run_dir / "session_restore.json";
    std::filesystem::create_directories(run_dir);

    const json state_payload = {
        {"current_task", "Inspect stale recent session"},
        {"session_id", "stale-recent-session"},
        {"session_title", "Stale Recent Session"},
        {"phase", "execution"},
        {"saved_at", "20260506_090000"},
        {"target_project_path", "C:/repo/team"},
        {"run_artifact_dir", run_dir.string()},
        {"shutdown_state", "running"},
        {"session_pid", 999999999u},
    };
    {
        std::ofstream output(state_path, std::ios::binary);
        ASSERT_TRUE(output.is_open());
        output << state_payload.dump(2);
    }

    const json recent = json::array({
        {
            {"state_path", state_path.string()},
            {"run_dir", run_dir.string()},
            {"session_id", "stale-recent-session"},
            {"session_title", "Stale Recent Session"},
            {"task_excerpt", "Inspect stale recent session"},
            {"phase", "execution"},
            {"saved_at", "20260506_090000"},
            {"project_path", "C:/repo/team"},
            {"shutdown_state", "running"},
            {"session_pid", 999999999u},
        },
    });
    {
        std::ofstream output(dir / "recent_sessions.json", std::ios::binary);
        ASSERT_TRUE(output.is_open());
        output << recent.dump(2);
    }

    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState refresh_wf;
    bool fallback_scanned = false;
    service.refreshRecentRestoreEntries({
        .wf = refresh_wf,
        .recent_restore_fallback_scanned = fallback_scanned,
        .derive_session_title = [](const std::string& task, const std::string&) {
            return task;
        },
    });

    ASSERT_EQ(refresh_wf.recent_restore_entries.size(), 1u);
    EXPECT_EQ(refresh_wf.recent_restore_entries.front().session_id, "stale-recent-session");
    EXPECT_EQ(refresh_wf.recent_restore_entries.front().shutdown_state, "abrupt");
}

TEST(SessionRestoreServiceTest, BuildSnapshotProducesStableJsonForMinimalState) {
    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState wf;
    wf.run_mode = team_app::TeamRunMode::Simple;
    wf.current_task_utf8 = "Ship the port";
    wf.project_scan_status = "ok";
    wf.project_summary = "repo summary";
    wf.local_environment_note = "Use build-host for shared C++ checks on this checkout.";
    wf.session_title = "Port Session";
    wf.mcp_status = "ready";
    wf.mcp_detail = "configured";
    wf.trust_status = "trusted";
    wf.pending_trust_project = "C:/repo/team";
    wf.network_available = false;
    wf.session_id = "sess-42";
    wf.shutdown_reason = "timer";

    EmptyHost host;
    const std::error_code ec{};
    const auto actual = service.buildSnapshot({
        .wf = wf,
        .host = host,
        .hwnd_value = 99,
        .current_tab = 1,
        .phase_label = "planning",
        .prompt_text = "Prompt body",
        .window_title = "Wizard Team App",
        .team_plan_path = std::filesystem::path("C:/tmp/team_plan.md"),
        .selected_agent_id = "erasmus",
        .selected_terminal_id = "worker-1",
        .terminal_tab_count = 0,
        .terminal_show_low_signal = true,
        .automation_prefix = "auto-prefix",
        .artifact_dir = std::filesystem::path("C:/tmp/artifacts"),
        .automation_cmd_path = std::filesystem::path("C:/tmp/cmd.json"),
        .automation_resp_path = std::filesystem::path("C:/tmp/resp.json"),
        .run_artifact_dir = std::filesystem::path("C:/tmp/run"),
        .run_log_path = std::filesystem::path("C:/tmp/run/log.jsonl"),
        .restore_state_path = std::filesystem::path("C:/tmp/run/session_restore.json"),
        .default_profile = LaunchProfile{.preset = LaunchPreset::Codex},
        .fenrus_launcher_override = std::nullopt,
        .fenrus_launcher_follows_shared_profile = false,
        .codex_cli_available = true,
        .codex_cli_path = "C:/bin/codex.exe",
        .open_incident_count = 3,
        .sidebar_art_enabled = true,
        .sidebar_art_frame = 7,
        .profile_for_agent = [](const std::string&) { return LaunchProfile{}; },
        .provider_for_agent = [](const std::string&, const LaunchProfile&) { return std::string("unused"); },
        .status_reason_for_agent = [](const std::string&) { return std::string("unused"); },
        .approval_state_for_agent = [](const std::string&) { return std::string("unused"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
    });

    std::error_code beacon_ec;
    const auto beacon_path =
        (std::filesystem::temp_directory_path(beacon_ec) / "wizard_team_app" / "active_instances.json")
            .string();

    const json expected = {
        {"active_provider_by_agent", json::object()},
        {"agent_attention_summary_by_agent", json::object()},
        {"agent_approval_state_by_agent", json::object()},
        {"agent_needs_attention_by_agent", json::object()},
        {"agent_protocol_state_by_agent", json::object()},
        {"agent_server_wait_ms_by_agent", json::object()},
        {"agent_status_by_agent", json::object()},
        {"agent_status_reason_by_agent", json::object()},
        {"agent_waiting_for_server_by_agent", json::object()},
        {"agents", 0},
        {"artifact_dir", "C:/tmp/artifacts"},
        {"automation_prefix", "auto-prefix"},
        {"background_launch_mode", false},
        {"beacon_path", beacon_path},
        {"chat_lines", 0},
        {"cmd_path", "C:/tmp/cmd.json"},
        {"codex_cli_available", true},
        {"codex_cli_path", "C:/bin/codex.exe"},
        {"completion_review_states", json::object()},
        {"default_profile", json::object()},
        {"default_provider", "codex"},
        {"desired_launch_profile_by_agent", json::object()},
        {"fenrus_launcher_follows_shared_profile", false},
        {"fenrus_launcher_selection", "default"},
        {"follow_up_items", json::object()},
        {"headless_prompts", false},
        {"hwnd", 99},
        {"inspection_state",
         {
             {"active_intervention_id", ""},
             {"blocked_workstream_ids", json::array()},
             {"last_control_plane_heartbeat_tick", 0},
             {"last_scheduler_tick", 0},
             {"last_snapshot_tick", 0},
             {"last_wait_reason", ""},
             {"queued_follow_up_ids", json::array()},
             {"ready_workstream_ids", json::array()},
             {"snapshot_stale", false},
             {"waiting_workstream_ids", json::array()},
         }},
        {"interventions", json::object()},
        {"local_environment_note", "Use build-host for shared C++ checks on this checkout."},
        {"mcp_detail", "configured"},
        {"mcp_status", "ready"},
        {"network_available", false},
        {"open_incident_count", 3},
        {"pending_resumes", 0},
        {"pending_resume_agents", json::array()},
        {"pending_trust_project", "C:/repo/team"},
        {"phase", "planning"},
        {"project_scan_error", ""},
        {"project_scan_status", "ok"},
        {"project_summary", "repo summary"},
        {"prompt", "Prompt body"},
        {"recent_restore_sessions", json::array()},
        {"resp_path", "C:/tmp/resp.json"},
        {"restore_state_path", "C:/tmp/run/session_restore.json"},
        {"run_artifact_dir", "C:/tmp/run"},
        {"run_log_path", "C:/tmp/run/log.jsonl"},
        {"selected_agent", "erasmus"},
        {"selected_terminal_id", "worker-1"},
        {"session_backend_by_agent", json::object()},
        {"session_id", "sess-42"},
        {"session_id_display", "sess-42"},
        {"session_launch_profile_by_agent", json::object()},
        {"session_title", "Port Session"},
        {"shutdown_reason", "timer"},
        {"shutdown_state", "running"},
        {"sidebar_art_enabled", true},
        {"sidebar_art_frame", 7},
        {"simple_execution_agent", ""},
        {"simple_supervisor_agent", ""},
        {"status", "ok"},
        {"tab", 1},
        {"task_nodes", json::object()},
        {"task", "Ship the port"},
        {"team_mode", "simple"},
        {"team_plan_path", "C:/tmp/team_plan.md"},
        {"terminal_mode", "readable"},
        {"terminal_show_low_signal", true},
        {"terminal_tab_count", 0},
        {"token_metrics",
         {
             {"estimated_tokens_saved", 0},
             {"fallback_count", 0},
             {"interactive_sessions", 0},
             {"local_llm_calls", 0},
             {"preprocessed_calls", 0},
             {"subworker_escalations", 0},
             {"subworker_light_model_launches", 0},
             {"subworker_strong_model_launches", 0},
             {"total_agent_calls", 0},
         }},
        {"tree_children_by_agent", json::object()},
        {"trust_status", "trusted"},
        {"window_title", "Wizard Team App"},
        {"worker_subplan_states", json::object()},
        {"workflow_graph", json::array()},
        {"workstreams", json::object()},
        {"review_gates", json::object()},
        {"reviewer_decisions", json::object()},
    };

EXPECT_EQ(actual, expected.dump());
}

TEST(SessionRestoreServiceTest, BuildSnapshotAddsCompactSessionIdDisplayFields) {
    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState wf;
    wf.session_id = "_auto_gui_6372_console_6372_console_18888_20260422_165237";
    wf.recent_restore_entries.push_back(team_app::RecentRestoreEntry{
        .state_path = std::filesystem::path("C:/tmp/restore/session_restore.json"),
        .run_dir = std::filesystem::path("C:/tmp/restore"),
        .session_id = "verify_slava_restore2_console_1980_console_23116_20260422_150332",
        .session_title = "Restore me",
        .task_excerpt = "Task excerpt",
        .phase = "complete",
        .saved_at = "20260422_151153",
        .project_path = "C:/repo/SlavaTask",
        .session_pid = 23116,
        .shutdown_state = "clean",
    });

    EmptyHost host;
    const json actual = json::parse(service.buildSnapshot({
        .wf = wf,
        .host = host,
        .window_title = "[#18888] Restore me - Wizard Erasmus",
        .profile_for_agent = [](const std::string&) { return LaunchProfile{}; },
        .provider_for_agent = [](const std::string&, const LaunchProfile&) { return std::string("unused"); },
        .status_reason_for_agent = [](const std::string&) { return std::string("unused"); },
        .approval_state_for_agent = [](const std::string&) { return std::string("unused"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
    }));

    EXPECT_EQ(actual.value("session_id_display", std::string{}), "18888");
    ASSERT_TRUE(actual.contains("recent_restore_sessions"));
    ASSERT_EQ(actual["recent_restore_sessions"].size(), 1);
    EXPECT_EQ(actual["recent_restore_sessions"][0].value("session_id_display", std::string{}), "23116");
}

TEST(SessionRestoreServiceTest, PersistRestorableSessionStateSanitizesInvalidUtf8BeforeDump) {
    const auto dir = uniqueTempDir("wizard_session_restore_persist");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto run_dir = dir / "runs" / "session";
    const auto state_path = run_dir / "session_restore.json";
    const auto recent_index_path = dir / "recent_sessions.json";

    std::string invalid_utf8 = "before-bytes ";
    invalid_utf8.push_back(static_cast<char>(0x80));
    invalid_utf8 += " after";
    const std::string sanitized = team_app::sanitizeUtf8(invalid_utf8);

    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState wf;
    wf.session_id = "sess-invalid";
    wf.current_task_utf8 = "Persist restored session";
    wf.session_title = invalid_utf8;
    wf.last_completed_response["worker-3"] = invalid_utf8;
    wf.deferred_follow_up_notes.push_back(invalid_utf8);

    team_app::runtime::SessionSnapshot snapshot;
    snapshot.id = "worker-3-session";
    snapshot.role = "worker";
    snapshot.label = L"Worker 3";
    snapshot.status = team_app::runtime::SessionStatus::Running;
    snapshot.output_buffer = invalid_utf8;
    snapshot.raw_output_buffer = invalid_utf8;
    snapshot.current_run_turn = team_app::runtime::QueuedTurn{
        .prompt = invalid_utf8,
        .tag = invalid_utf8,
    };

    MutableHost host;
    host.add(std::move(snapshot));

    std::mutex chat_mutex;
    const std::map<std::string, LaunchProfile> agent_overrides;
    const std::optional<LaunchPreset> fenrus_launcher_override = std::nullopt;
    const LaunchProfile default_profile{};
    EXPECT_NO_THROW(service.persistRestorableSessionState({
        .wf = wf,
        .host = host,
        .chat_mutex = chat_mutex,
        .agent_overrides = agent_overrides,
        .fenrus_launcher_override = fenrus_launcher_override,
        .fenrus_launcher_follows_shared_profile = false,
        .run_artifact_dir = run_dir,
        .restore_state_path = state_path,
        .default_profile = default_profile,
        .current_tab = 0,
        .current_session_chat_start_index = 0,
        .selected_agent_id = "worker-3",
        .selected_terminal_agent_id = "worker-3",
        .terminal_show_low_signal = false,
        .chat_input_text = invalid_utf8,
        .terminal_input_text = invalid_utf8,
        .current_phase_label = [] { return std::string("execution"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
        .resolve_agent_id_for_session = [](std::string_view session_id) {
            return std::string(session_id);
        },
    }, false));

    const json persisted = readJsonFileForTest(state_path);
    EXPECT_EQ(persisted.value("session_title", std::string{}), sanitized);
    ASSERT_TRUE(persisted.contains("deferred_follow_up_notes"));
    ASSERT_TRUE(persisted["deferred_follow_up_notes"].is_array());
    ASSERT_FALSE(persisted["deferred_follow_up_notes"].empty());
    EXPECT_EQ(persisted["deferred_follow_up_notes"].front().get<std::string>(), sanitized);
    EXPECT_EQ(persisted["last_completed_response"]["worker-3"].get<std::string>(), sanitized);
    ASSERT_TRUE(persisted.contains("payload_sidecars"));
    ASSERT_TRUE(persisted["payload_sidecars"].contains("ui_state_payload"));
    const auto ui_state_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["ui_state_payload"].value("path", std::string{}));
    const json ui_state_payload = readJsonFileForTest(ui_state_path);
    EXPECT_EQ(ui_state_payload.value("chat_input", std::string{}), sanitized);
    EXPECT_EQ(ui_state_payload.value("terminal_input", std::string{}), sanitized);
    ASSERT_TRUE(persisted["payload_sidecars"].contains("processes"));
    const auto processes_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["processes"].value("path", std::string{}));
    const json persisted_processes = readJsonFileForTest(processes_path);
    ASSERT_TRUE(persisted_processes.is_array());
    ASSERT_EQ(persisted_processes.size(), 1u);
    EXPECT_EQ(persisted_processes[0]["output_buffer"].get<std::string>(), sanitized);
    EXPECT_EQ(persisted_processes[0]["raw_output_buffer"].get<std::string>(), sanitized);

    std::ifstream recent_input(recent_index_path, std::ios::binary);
    ASSERT_TRUE(recent_input.is_open());
    const json recent = json::parse(
        std::string((std::istreambuf_iterator<char>(recent_input)),
                    std::istreambuf_iterator<char>()));
    ASSERT_TRUE(recent.is_array());
    ASSERT_EQ(recent.size(), 1u);
    EXPECT_EQ(recent[0].value("session_title", std::string{}), sanitized);
}

TEST(SessionRestoreServiceTest, PersistRestorableSessionStateSanitizesInvalidUtf8InPendingAndFailedTurns) {
    const auto dir = uniqueTempDir("wizard_session_restore_pending_failed_utf8");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto run_dir = dir / "runs" / "session";
    const auto state_path = run_dir / "session_restore.json";

    std::string invalid_utf8 = "before-bytes ";
    invalid_utf8.push_back(static_cast<char>(0xE2));
    invalid_utf8.push_back(static_cast<char>(0x82));
    invalid_utf8 += " after";
    const std::string sanitized = team_app::sanitizeUtf8(invalid_utf8);

    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState wf;
    wf.session_id = "sess-pending-failed";
    wf.current_task_utf8 = "Persist invalid pending and failed turn strings";

    team_app::runtime::SessionSnapshot snapshot;
    snapshot.id = "worker-2-session";
    snapshot.role = "worker";
    snapshot.label = L"Worker 2";
    snapshot.status = team_app::runtime::SessionStatus::Running;
    snapshot.current_run_turn = team_app::runtime::QueuedTurn{
        .prompt = invalid_utf8,
        .tag = invalid_utf8,
        .resume_context = true,
    };
    snapshot.failed_turn = team_app::runtime::FailedTurn{
        .prompt = invalid_utf8,
        .tag = invalid_utf8,
        .detail = invalid_utf8,
        .exit_code = 7,
        .likely_transient = true,
    };

    MutableHost host;
    host.add(std::move(snapshot));

    std::mutex chat_mutex;
    const std::map<std::string, LaunchProfile> agent_overrides;
    const std::optional<LaunchPreset> fenrus_launcher_override = std::nullopt;
    const LaunchProfile default_profile{};
    EXPECT_NO_THROW(service.persistRestorableSessionState({
        .wf = wf,
        .host = host,
        .chat_mutex = chat_mutex,
        .agent_overrides = agent_overrides,
        .fenrus_launcher_override = fenrus_launcher_override,
        .fenrus_launcher_follows_shared_profile = false,
        .run_artifact_dir = run_dir,
        .restore_state_path = state_path,
        .default_profile = default_profile,
        .current_tab = 0,
        .current_session_chat_start_index = 0,
        .selected_agent_id = "worker-2",
        .selected_terminal_agent_id = "worker-2",
        .terminal_show_low_signal = false,
        .chat_input_text = {},
        .terminal_input_text = {},
        .current_phase_label = [] { return std::string("execution"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
        .resolve_agent_id_for_session = [](std::string_view session_id) {
            return std::string(session_id);
        },
    }, false));

    const json persisted = readJsonFileForTest(state_path);
    ASSERT_TRUE(persisted.contains("payload_sidecars"));
    ASSERT_TRUE(persisted["payload_sidecars"].contains("pending_resumes_payload"));
    const auto pending_resumes_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["pending_resumes_payload"].value("path", std::string{}));
    const json pending_resumes_payload = readJsonFileForTest(pending_resumes_path);
    ASSERT_TRUE(pending_resumes_payload.contains("pending_agent_resumes"));
    ASSERT_TRUE(pending_resumes_payload["pending_agent_resumes"].contains("worker-2-session"));
    EXPECT_EQ(
        pending_resumes_payload["pending_agent_resumes"]["worker-2-session"]["prompt"].get<std::string>(),
        sanitized);
    EXPECT_EQ(
        pending_resumes_payload["pending_agent_resumes"]["worker-2-session"]["tag"].get<std::string>(),
        sanitized);
    EXPECT_EQ(
        pending_resumes_payload["pending_agent_resumes"]["worker-2-session"]["detail"].get<std::string>(),
        "This Codex turn was interrupted when Team App closed. Restore and continue this step.");
    EXPECT_TRUE(
        pending_resumes_payload["pending_agent_resumes"]["worker-2-session"]["automatic_retry"].get<bool>());
    ASSERT_TRUE(persisted["payload_sidecars"].contains("processes"));
    const auto processes_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["processes"].value("path", std::string{}));
    const json persisted_processes = readJsonFileForTest(processes_path);
    ASSERT_TRUE(persisted_processes.is_array());
    ASSERT_EQ(persisted_processes.size(), 1u);
    EXPECT_EQ(persisted_processes[0]["current_run_task"]["prompt"].get<std::string>(), sanitized);
    EXPECT_EQ(persisted_processes[0]["current_run_task"]["tag"].get<std::string>(), sanitized);
    EXPECT_EQ(persisted_processes[0]["failed_run"]["prompt"].get<std::string>(), sanitized);
    EXPECT_EQ(persisted_processes[0]["failed_run"]["tag"].get<std::string>(), sanitized);
    EXPECT_EQ(persisted_processes[0]["failed_run"]["detail"].get<std::string>(), sanitized);
}

TEST(SessionRestoreServiceTest, PersistAndRestoreStructuredWorkflowState) {
    const auto dir = uniqueTempDir("wizard_session_restore_structured_workflow");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto run_dir = dir / "runs" / "session";
    const auto state_path = run_dir / "session_restore.json";

    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState wf;
    wf.session_id = "sess-structured";
    wf.current_task_utf8 = "Keep one worker lane active while Fenrus reviews the run.";
    wf.session_title = "Structured Workflow";
    wf.next_workflow_object_id = 7;

    team_app::PlanDraft plan;
    plan.id = "plan-1";
    plan.worker_count = 1;
    plan.plan_text = "WORKER_COUNT: 1\n\nWorker 1: own the implementation lane.";
    plan.review_gate_id = "review-gate-1";
    plan.approved = true;
    plan.meta.owner = "erasmus";
    plan.meta.status = "approved";
    wf.active_plan_draft = plan;

    team_app::Workstream workstream;
    workstream.id = "workstream-1";
    workstream.agent_id = "worker-1";
    workstream.assignment = "Worker 1: own the implementation lane.";
    workstream.execution_contract = "EXECUTION_MODE: DIRECT\nGoal: ship the change.";
    workstream.task_node_ids = {"task-1"};
    workstream.accepted = false;
    workstream.ready_to_schedule = true;
    workstream.meta.owner = "worker-1";
    workstream.meta.status = "ready";
    workstream.lane_state.goal = "Ship the implementation lane.";
    workstream.lane_state.owned_scope = "src/team_app/session_restore_service.cpp";
    workstream.lane_state.dependencies = {"worker-0"};
    workstream.lane_state.verification_target = "Run SessionRestoreServiceTest.";
    workstream.lane_state.context_contract.context_area =
        "src/team_app/session_restore_service.cpp and tests/unit/session_restore_service_test.cpp";
    workstream.lane_state.context_contract.do_not_inspect =
        "runtime logs and unrelated UI files";
    workstream.lane_state.context_contract.first_reads =
        "session_restore_service.cpp serializer helpers and this test";
    workstream.lane_state.context_contract.tool_hints =
        "rg and focused wizard_tests SessionRestoreServiceTest filter";
    workstream.lane_state.context_contract.token_tip =
        "read only restore JSON helper slices";
    workstream.lane_state.context_contract.verification =
        "restore round-trip preserves lane state and context contract";
    wf.workstreams[workstream.id] = workstream;

    team_app::WorkerSubplanState subplan;
    subplan.assignment = workstream.assignment;
    subplan.plan = workstream.execution_contract;
    subplan.execute_directly = true;
    subplan.lane_state = workstream.lane_state;
    wf.worker_subplan_states["worker-1"] = subplan;

    team_app::TaskNode task;
    task.id = "task-1";
    task.agent_id = "worker-1";
    task.parent_workstream_id = "workstream-1";
    task.instruction = "Execute the bounded implementation lane.";
    task.execution_mode = "direct";
    task.meta.owner = "worker-1";
    task.meta.status = "working";
    wf.task_nodes[task.id] = task;

    team_app::ReviewGate gate;
    gate.id = "review-gate-1";
    gate.scope_id = "plan-1";
    gate.blocking_reviewer = "fenrus";
    gate.stage = "plan";
    gate.decision = "approved";
    gate.meta.owner = "fenrus";
    gate.meta.status = "approved";
    wf.review_gates[gate.id] = gate;
    wf.plan_review_pending = true;
    wf.plan_revision_prompt_pending = true;

    team_app::Intervention intervention;
    intervention.id = "intervention-1";
    intervention.source = "fenrus";
    intervention.target_scope_id = "workstream-1";
    intervention.target_agent_id = "worker-1";
    intervention.type = "redirect";
    intervention.instruction = "Tighten verification before claiming completion.";
    intervention.active = true;
    intervention.meta.owner = "fenrus";
    intervention.meta.status = "active";
    wf.interventions[intervention.id] = intervention;
    wf.worker_redirects_without_progress["worker-1"] = 2;
    wf.worker_progress_marker_at_redirect["worker-1"] = "derived=planning;launch=0";
    wf.worker_transcript_size_at_redirect["worker-1"] = 128;
    wf.worker_last_redirect_instruction["worker-1"] =
        "Ship the smallest concrete fix now.";

    team_app::FollowUpItem follow_up;
    follow_up.id = "follow-up-1";
    follow_up.source = "user";
    follow_up.mode = "defer";
    follow_up.scope_kind = "run";
    follow_up.scope_id = "sess-structured";
    follow_up.effect = "validate";
    follow_up.target_owner = "erasmus";
    follow_up.detail = "Run the slower validation after the current lane completes.";
    follow_up.active = true;
    follow_up.meta.owner = "erasmus";
    follow_up.meta.status = "queued";
    wf.follow_up_items[follow_up.id] = follow_up;

    wf.inspection_state.last_wait_reason = "waiting for worker-1 to finish current implementation";
    wf.inspection_state.ready_workstream_ids = {"workstream-1"};
    wf.inspection_state.queued_follow_up_ids = {"follow-up-1"};
    wf.inspection_state.active_intervention_id = "intervention-1";

    MutableHost host;
    std::mutex chat_mutex;
    const std::map<std::string, LaunchProfile> agent_overrides;
    const std::optional<LaunchPreset> fenrus_launcher_override = std::nullopt;
    const LaunchProfile default_profile{};
    service.persistRestorableSessionState({
        .wf = wf,
        .host = host,
        .chat_mutex = chat_mutex,
        .agent_overrides = agent_overrides,
        .fenrus_launcher_override = fenrus_launcher_override,
        .fenrus_launcher_follows_shared_profile = false,
        .run_artifact_dir = run_dir,
        .restore_state_path = state_path,
        .default_profile = default_profile,
        .current_tab = 0,
        .current_session_chat_start_index = 0,
        .selected_agent_id = "worker-1",
        .selected_terminal_agent_id = "worker-1",
        .terminal_show_low_signal = false,
        .chat_input_text = {},
        .terminal_input_text = {},
        .current_phase_label = [] { return std::string("execution"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
        .resolve_agent_id_for_session = [](std::string_view session_id) {
            return std::string(session_id);
        },
    }, false);

    const auto restored = service.loadRestoreState({
        .state_path = state_path,
        .fallback_session_id = "fallback-session",
        .current_tick_ms = 100,
        .erana_enabled = false,
        .derive_session_title = [](const std::string&, const std::string&) {
            return std::string("Structured Workflow");
        },
        .launch_profile_from_json = launchProfileFromJsonForTest,
        .is_recoverable_failed_turn = [](std::string_view) { return false; },
    });

    ASSERT_TRUE(restored.has_value());
    ASSERT_TRUE(restored->wf.active_plan_draft.has_value());
    EXPECT_EQ(restored->wf.active_plan_draft->id, "plan-1");
    ASSERT_TRUE(restored->wf.workstreams.contains("workstream-1"));
    EXPECT_EQ(restored->wf.workstreams.at("workstream-1").agent_id, "worker-1");
    EXPECT_EQ(restored->wf.workstreams.at("workstream-1").lane_state.context_contract.context_area,
              "src/team_app/session_restore_service.cpp and tests/unit/session_restore_service_test.cpp");
    ASSERT_TRUE(restored->wf.worker_subplan_states.contains("worker-1"));
    EXPECT_EQ(restored->wf.worker_subplan_states.at("worker-1").lane_state.context_contract.verification,
              "restore round-trip preserves lane state and context contract");
    ASSERT_EQ(restored->wf.worker_subplan_states.at("worker-1").lane_state.dependencies.size(), 1u);
    EXPECT_EQ(restored->wf.worker_subplan_states.at("worker-1").lane_state.dependencies.front(),
              "worker-0");
    ASSERT_TRUE(restored->wf.task_nodes.contains("task-1"));
    EXPECT_EQ(restored->wf.task_nodes.at("task-1").execution_mode, "direct");
    ASSERT_TRUE(restored->wf.review_gates.contains("review-gate-1"));
    EXPECT_EQ(restored->wf.review_gates.at("review-gate-1").blocking_reviewer, "fenrus");
    EXPECT_TRUE(restored->wf.plan_review_pending);
    EXPECT_TRUE(restored->wf.plan_revision_prompt_pending);
    ASSERT_TRUE(restored->wf.interventions.contains("intervention-1"));
    ASSERT_TRUE(restored->wf.follow_up_items.contains("follow-up-1"));
    ASSERT_TRUE(restored->wf.worker_redirects_without_progress.contains("worker-1"));
    EXPECT_EQ(restored->wf.worker_redirects_without_progress.at("worker-1"), 2);
    ASSERT_TRUE(restored->wf.worker_progress_marker_at_redirect.contains("worker-1"));
    EXPECT_EQ(restored->wf.worker_progress_marker_at_redirect.at("worker-1"),
              "derived=planning;launch=0");
    ASSERT_TRUE(restored->wf.worker_transcript_size_at_redirect.contains("worker-1"));
    EXPECT_EQ(restored->wf.worker_transcript_size_at_redirect.at("worker-1"), 128u);
    ASSERT_TRUE(restored->wf.worker_last_redirect_instruction.contains("worker-1"));
    EXPECT_EQ(restored->wf.worker_last_redirect_instruction.at("worker-1"),
              "Ship the smallest concrete fix now.");
    EXPECT_EQ(restored->wf.inspection_state.active_intervention_id, "intervention-1");
    EXPECT_EQ(restored->wf.next_workflow_object_id, 7);
}

TEST(SessionRestoreServiceTest, PersistWritesBulkyPayloadSidecarsAndLoadsThemBack) {
    const auto dir = uniqueTempDir("wizard_session_restore_sidecars");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto run_dir = dir / "runs" / "session";
    const auto state_path = run_dir / "session_restore.json";

    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState wf;
    wf.session_id = "sess-sidecars";
    wf.phase = team_app::Phase::Execution;
    wf.current_task_utf8 = "Persist hot metadata separately from bulky payloads.";
    wf.session_title = "Sidecar Restore";
    wf.project_summary = "This project summary should live in a sidecar.";
    wf.synthesis_result = "Synthesis text should also move out of the hot restore file.";
    wf.validation_result = "Validation text should also move out of the hot restore file.";
    wf.recent_result_summary = "Recent summary sidecar payload.";
    wf.pending_agent_resumes["worker-1"] = {
        .prompt = "continue",
        .tag = "follow-up",
        .detail = "resume work",
        .automatic_retry = true,
        .queued_tick = 42,
    };
    wf.chat_lines.push_back(team_app::ChatLine{L"System", L"Large chat payload line", 0, false});
    wf.tree_agents.push_back({"worker-1", L"Worker 1", "worker", "running", {}});

    MutableHost host;
    team_app::runtime::SessionSnapshot snapshot;
    snapshot.id = "worker-1-session";
    snapshot.role = "worker";
    snapshot.label = L"Worker 1";
    snapshot.status = team_app::runtime::SessionStatus::Running;
    snapshot.output_buffer = "worker output";
    snapshot.current_run_turn = team_app::runtime::QueuedTurn{
        .prompt = "continue",
        .tag = "follow-up",
    };
    host.add(std::move(snapshot));

    std::mutex chat_mutex;
    const std::map<std::string, LaunchProfile> agent_overrides;
    const std::optional<LaunchPreset> fenrus_launcher_override = std::nullopt;
    const LaunchProfile default_profile{};
    service.persistRestorableSessionState({
        .wf = wf,
        .host = host,
        .chat_mutex = chat_mutex,
        .agent_overrides = agent_overrides,
        .fenrus_launcher_override = fenrus_launcher_override,
        .fenrus_launcher_follows_shared_profile = false,
        .run_artifact_dir = run_dir,
        .restore_state_path = state_path,
        .default_profile = default_profile,
        .current_tab = 0,
        .current_session_chat_start_index = 0,
        .selected_agent_id = "worker-1",
        .selected_terminal_agent_id = "worker-1",
        .terminal_show_low_signal = false,
        .chat_input_text = {},
        .terminal_input_text = {},
        .current_phase_label = [] { return std::string("execution"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
        .resolve_agent_id_for_session = [](std::string_view session_id) {
            return std::string(session_id);
        },
    }, false);

    const json persisted = readJsonFileForTest(state_path);
    ASSERT_TRUE(persisted.contains("payload_sidecars"));
    EXPECT_FALSE(persisted.contains("chat_lines"));
    EXPECT_FALSE(persisted.contains("tree_agents"));
    EXPECT_FALSE(persisted.contains("processes"));
    EXPECT_FALSE(persisted.contains("project_summary"));
    EXPECT_FALSE(persisted.contains("saved_at"));
    EXPECT_FALSE(persisted.contains("selected_agent_id"));
    EXPECT_FALSE(persisted.contains("pending_agent_resumes"));
    EXPECT_TRUE(persisted["payload_sidecars"].contains("summary_payload"));
    EXPECT_TRUE(persisted["payload_sidecars"].contains("runtime_liveness_payload"));
    EXPECT_TRUE(persisted["payload_sidecars"].contains("ui_state_payload"));
    EXPECT_TRUE(persisted["payload_sidecars"].contains("pending_resumes_payload"));
    EXPECT_TRUE(persisted["payload_sidecars"].contains("chat_lines"));
    EXPECT_TRUE(persisted["payload_sidecars"].contains("tree_agents"));
    EXPECT_TRUE(persisted["payload_sidecars"].contains("processes"));

    const auto runtime_liveness_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["runtime_liveness_payload"].value("path", std::string{}));
    const json runtime_liveness_payload = readJsonFileForTest(runtime_liveness_path);
    EXPECT_EQ(runtime_liveness_payload.value("phase", std::string{}), "execution");
    EXPECT_TRUE(runtime_liveness_payload.contains("saved_at"));

    const auto ui_state_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["ui_state_payload"].value("path", std::string{}));
    const json ui_state_payload = readJsonFileForTest(ui_state_path);
    EXPECT_EQ(ui_state_payload.value("selected_agent_id", std::string{}), "worker-1");
    EXPECT_EQ(ui_state_payload.value("selected_terminal_agent_id", std::string{}), "worker-1");

    const auto pending_resumes_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["pending_resumes_payload"].value("path", std::string{}));
    const json pending_resumes_payload = readJsonFileForTest(pending_resumes_path);
    ASSERT_TRUE(pending_resumes_payload.contains("pending_agent_resumes"));
    EXPECT_TRUE(pending_resumes_payload["pending_agent_resumes"].contains("worker-1"));

    const auto summary_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["summary_payload"].value("path", std::string{}));
    const json summary_payload = readJsonFileForTest(summary_path);
    EXPECT_EQ(summary_payload.value("project_summary", std::string{}),
              "This project summary should live in a sidecar.");
    EXPECT_EQ(summary_payload.value("synthesis_result", std::string{}),
              "Synthesis text should also move out of the hot restore file.");
    EXPECT_EQ(summary_payload.value("validation_result", std::string{}),
              "Validation text should also move out of the hot restore file.");
    EXPECT_EQ(summary_payload.value("recent_result_summary", std::string{}),
              "Recent summary sidecar payload.");

    const auto chat_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["chat_lines"].value("path", std::string{}));
    const json chat_payload = readJsonFileForTest(chat_path);
    ASSERT_TRUE(chat_payload.is_array());
    ASSERT_EQ(chat_payload.size(), 1u);
    EXPECT_EQ(chat_payload.front().value("text", std::string{}), "Large chat payload line");

    const auto tree_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["tree_agents"].value("path", std::string{}));
    const json tree_payload = readJsonFileForTest(tree_path);
    ASSERT_TRUE(tree_payload.is_array());

    const auto process_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["processes"].value("path", std::string{}));
    const json process_payload = readJsonFileForTest(process_path);
    ASSERT_TRUE(process_payload.is_array());
    ASSERT_EQ(process_payload.size(), 1u);
    EXPECT_EQ(process_payload.front().value("id", std::string{}), "worker-1-session");

    auto restored = service.loadRestoreState({
        .state_path = state_path,
        .fallback_session_id = "fallback",
        .current_tick_ms = 12345,
        .erana_enabled = false,
        .derive_session_title = {},
        .launch_profile_from_json = [](const json&) { return LaunchProfile{}; },
        .is_recoverable_failed_turn = [](std::string_view) { return false; },
    });
    ASSERT_TRUE(restored.has_value());
    ASSERT_EQ(restored->wf.chat_lines.size(), 1u);
    EXPECT_EQ(restored->wf.chat_lines.front().text, L"Large chat payload line");
    ASSERT_EQ(restored->session_states.size(), 1u);
    EXPECT_EQ(restored->wf.project_summary, "This project summary should live in a sidecar.");
}

TEST(SessionRestoreServiceTest, PersistRestorableSessionStateSkipsInertRuntimeSessions) {
    const auto dir = uniqueTempDir("wizard_session_restore_skip_inert_processes");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto run_dir = dir / "runs" / "session";
    const auto state_path = run_dir / "session_restore.json";

    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState wf;
    wf.session_id = "sess-skip-inert-processes";
    wf.phase = team_app::Phase::Execution;
    wf.current_task_utf8 = "Persist only actionable runtime sessions.";
    wf.session_title = "Skip Inert Runtime Sessions";

    MutableHost host;
    team_app::runtime::SessionSnapshot inert_fenrus;
    inert_fenrus.id = "fenrus";
    inert_fenrus.role = "leader";
    inert_fenrus.label = L"Fenrus";
    inert_fenrus.status = team_app::runtime::SessionStatus::Running;
    inert_fenrus.output_buffer = "old review shell";
    host.add(std::move(inert_fenrus));

    team_app::runtime::SessionSnapshot actionable_worker;
    actionable_worker.id = "worker-1-session";
    actionable_worker.role = "worker";
    actionable_worker.label = L"Worker 1";
    actionable_worker.status = team_app::runtime::SessionStatus::Running;
    actionable_worker.current_run_turn = team_app::runtime::QueuedTurn{
        .prompt = "Finish worker 1 task",
        .tag = "worker-1-task-1",
        .resume_context = true,
    };
    host.add(std::move(actionable_worker));

    std::mutex chat_mutex;
    service.persistRestorableSessionState({
        .wf = wf,
        .host = host,
        .chat_mutex = chat_mutex,
        .agent_overrides = {},
        .fenrus_launcher_override = std::nullopt,
        .fenrus_launcher_follows_shared_profile = true,
        .run_artifact_dir = run_dir,
        .restore_state_path = state_path,
        .default_profile = LaunchProfile{},
        .current_tab = 0,
        .current_session_chat_start_index = 0,
        .selected_agent_id = "worker-1",
        .selected_terminal_agent_id = "worker-1",
        .terminal_show_low_signal = false,
        .chat_input_text = {},
        .terminal_input_text = {},
        .current_phase_label = [] { return std::string("execution"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
        .resolve_agent_id_for_session = [](std::string_view process_id) {
            return process_id == "worker-1-session" ? std::string("worker-1") : std::string(process_id);
        },
    }, false);

    const json persisted = readJsonFileForTest(state_path);
    const auto process_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["processes"].value("path", std::string{}));
    const json process_payload = readJsonFileForTest(process_path);
    ASSERT_TRUE(process_payload.is_array());
    ASSERT_EQ(process_payload.size(), 1u);
    EXPECT_EQ(process_payload.front().value("id", std::string{}), "worker-1-session");
}

TEST(SessionRestoreServiceTest, PersistSkipsUnchangedSidecarWrites) {
    const auto dir = uniqueTempDir("wizard_session_restore_skip_unchanged");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto run_dir = dir / "runs" / "session";
    const auto state_path = run_dir / "session_restore.json";

    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState wf;
    wf.session_id = "sess-skip-unchanged";
    wf.current_task_utf8 = "Keep hot restore writes cheap when nothing changed.";
    wf.session_title = "Skip Unchanged Writes";
    wf.project_summary = "Large summary payload for sidecar stability.";
    wf.chat_lines.push_back(team_app::ChatLine{L"System", L"Stable chat payload", 0, false});
    wf.tree_agents.push_back({"worker-1", L"Worker 1", "worker", "running", {}});

    MutableHost host;
    team_app::runtime::SessionSnapshot snapshot;
    snapshot.id = "worker-1-session";
    snapshot.role = "worker";
    snapshot.label = L"Worker 1";
    snapshot.status = team_app::runtime::SessionStatus::Running;
    snapshot.output_buffer = "worker output";
    host.add(std::move(snapshot));

    std::mutex chat_mutex;
    const std::map<std::string, LaunchProfile> agent_overrides;
    const std::optional<LaunchPreset> fenrus_launcher_override = std::nullopt;
    const LaunchProfile default_profile{};
    const team_app::SessionRestoreService::PersistContext persist_context{
        .wf = wf,
        .host = host,
        .chat_mutex = chat_mutex,
        .agent_overrides = agent_overrides,
        .fenrus_launcher_override = fenrus_launcher_override,
        .fenrus_launcher_follows_shared_profile = false,
        .run_artifact_dir = run_dir,
        .restore_state_path = state_path,
        .default_profile = default_profile,
        .current_tab = 0,
        .current_session_chat_start_index = 0,
        .selected_agent_id = "worker-1",
        .selected_terminal_agent_id = "worker-1",
        .terminal_show_low_signal = false,
        .chat_input_text = {},
        .terminal_input_text = {},
        .current_phase_label = [] { return std::string("execution"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
        .resolve_agent_id_for_session = [](std::string_view session_id) {
            return std::string(session_id);
        },
    };

    service.persistRestorableSessionState(persist_context, false);
    const json persisted = readJsonFileForTest(state_path);
    const auto summary_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["summary_payload"].value("path", std::string{}));
    const auto chat_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["chat_lines"].value("path", std::string{}));
    const auto ui_state_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["ui_state_payload"].value("path", std::string{}));
    const auto summary_time_before = std::filesystem::last_write_time(summary_path);
    const auto chat_time_before = std::filesystem::last_write_time(chat_path);
    const auto ui_time_before = std::filesystem::last_write_time(ui_state_path);

    std::this_thread::sleep_for(std::chrono::milliseconds(1200));
    service.persistRestorableSessionState(persist_context, false);

    EXPECT_EQ(std::filesystem::last_write_time(summary_path), summary_time_before);
    EXPECT_EQ(std::filesystem::last_write_time(chat_path), chat_time_before);
    EXPECT_EQ(std::filesystem::last_write_time(ui_state_path), ui_time_before);
}

TEST(SessionRestoreServiceTest, RefreshRecentRestoreEntriesReadsSavedAtFromRuntimeLivenessSidecar) {
    const auto dir = uniqueTempDir("wizard_session_restore_recent_runtime");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto run_dir = dir / "runs" / "session";
    const auto state_path = run_dir / "session_restore.json";

    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState wf;
    wf.session_id = "sess-recent-runtime";
    wf.current_task_utf8 = "Keep recent restore discovery fast.";
    wf.session_title = "Recent Runtime Sidecar";

    EmptyHost host;
    std::mutex chat_mutex;
    const std::map<std::string, LaunchProfile> agent_overrides;
    const std::optional<LaunchPreset> fenrus_launcher_override = std::nullopt;
    const LaunchProfile default_profile{};
    service.persistRestorableSessionState({
        .wf = wf,
        .host = host,
        .chat_mutex = chat_mutex,
        .agent_overrides = agent_overrides,
        .fenrus_launcher_override = fenrus_launcher_override,
        .fenrus_launcher_follows_shared_profile = false,
        .run_artifact_dir = run_dir,
        .restore_state_path = state_path,
        .default_profile = default_profile,
        .current_tab = 0,
        .current_session_chat_start_index = 0,
        .selected_agent_id = {},
        .selected_terminal_agent_id = {},
        .terminal_show_low_signal = false,
        .chat_input_text = {},
        .terminal_input_text = {},
        .current_phase_label = [] { return std::string("idle"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
        .resolve_agent_id_for_session = [](std::string_view session_id) {
            return std::string(session_id);
        },
    }, false);

    json persisted = readJsonFileForTest(state_path);
    ASSERT_TRUE(persisted.contains("payload_sidecars"));
    ASSERT_TRUE(persisted["payload_sidecars"].contains("runtime_liveness_payload"));
    ASSERT_FALSE(persisted.contains("saved_at"));

    team_app::TeamWorkflowState refresh_wf;
    bool fallback_scanned = false;
    service.refreshRecentRestoreEntries({
        .wf = refresh_wf,
        .recent_restore_fallback_scanned = fallback_scanned,
        .derive_session_title = [](const std::string& task, const std::string&) {
            return task;
        },
    });

    ASSERT_FALSE(refresh_wf.recent_restore_entries.empty());
    const auto it = std::find_if(refresh_wf.recent_restore_entries.begin(),
                                 refresh_wf.recent_restore_entries.end(),
                                 [&](const team_app::RecentRestoreEntry& entry) {
                                     return entry.session_id == "sess-recent-runtime";
                                 });
    ASSERT_NE(it, refresh_wf.recent_restore_entries.end());
    EXPECT_EQ(it->phase, "idle");
    EXPECT_FALSE(it->saved_at.empty());
    EXPECT_EQ(it->shutdown_state, "running");
}

TEST(SessionRestoreServiceTest,
     LoadRestoreStatePrefersArchivedNonIdlePhaseOverIdleRuntimeLivenessSidecar) {
    const auto dir = uniqueTempDir("wizard_session_restore_phase_merge_load");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto run_dir = dir / "runs" / "session";
    const auto state_path = run_dir / "session_restore.json";

    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState wf;
    wf.session_id = "sess-phase-merge-load";
    wf.phase = team_app::Phase::Validation;
    wf.current_task_utf8 = "Preserve archived restore phase when runtime liveness is stale.";
    wf.session_title = "Phase Merge Load";
    wf.validation_result = "Validation already ran.";

    EmptyHost host;
    std::mutex chat_mutex;
    const std::map<std::string, LaunchProfile> agent_overrides;
    const std::optional<LaunchPreset> fenrus_launcher_override = std::nullopt;
    const LaunchProfile default_profile{};
    service.persistRestorableSessionState({
        .wf = wf,
        .host = host,
        .chat_mutex = chat_mutex,
        .agent_overrides = agent_overrides,
        .fenrus_launcher_override = fenrus_launcher_override,
        .fenrus_launcher_follows_shared_profile = false,
        .run_artifact_dir = run_dir,
        .restore_state_path = state_path,
        .default_profile = default_profile,
        .current_tab = 0,
        .current_session_chat_start_index = 0,
        .selected_agent_id = "erasmus",
        .selected_terminal_agent_id = "erasmus",
        .terminal_show_low_signal = false,
        .chat_input_text = {},
        .terminal_input_text = {},
        .current_phase_label = [] { return std::string("idle"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
        .resolve_agent_id_for_session = [](std::string_view session_id) {
            return std::string(session_id);
        },
    }, false);

    const json persisted = readJsonFileForTest(state_path);
    const auto runtime_liveness_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["runtime_liveness_payload"].value("path", std::string{}));
    json runtime_liveness_payload = readJsonFileForTest(runtime_liveness_path);
    runtime_liveness_payload["phase"] = "idle";
    std::ofstream runtime_liveness_output(runtime_liveness_path, std::ios::binary | std::ios::trunc);
    ASSERT_TRUE(runtime_liveness_output.is_open());
    runtime_liveness_output << runtime_liveness_payload.dump(2);
    runtime_liveness_output.close();

    const auto restored = service.loadRestoreState({
        .state_path = state_path,
        .fallback_session_id = "fallback-phase-load",
        .current_tick_ms = 12345,
        .erana_enabled = false,
        .derive_session_title = {},
        .launch_profile_from_json = [](const json&) { return LaunchProfile{}; },
        .is_recoverable_failed_turn = [](std::string_view) { return false; },
    });
    ASSERT_TRUE(restored.has_value());
    EXPECT_EQ(restored->wf.phase, team_app::Phase::Validation);
}

TEST(SessionRestoreServiceTest,
     RefreshRecentRestoreEntriesPrefersArchivedNonIdlePhaseOverIdleRuntimeLivenessSidecar) {
    const auto dir = uniqueTempDir("wizard_session_restore_phase_merge_recent");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto run_dir = dir / "runs" / "session";
    const auto state_path = run_dir / "session_restore.json";

    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState wf;
    wf.session_id = "sess-phase-merge-recent";
    wf.phase = team_app::Phase::Validation;
    wf.current_task_utf8 = "Keep archived phase in recent sessions when runtime liveness is stale.";
    wf.session_title = "Phase Merge Recent";
    wf.target_project_path = "C:/repo/team";
    wf.validation_result = "Validation already ran.";

    EmptyHost host;
    std::mutex chat_mutex;
    const std::map<std::string, LaunchProfile> agent_overrides;
    const std::optional<LaunchPreset> fenrus_launcher_override = std::nullopt;
    const LaunchProfile default_profile{};
    service.persistRestorableSessionState({
        .wf = wf,
        .host = host,
        .chat_mutex = chat_mutex,
        .agent_overrides = agent_overrides,
        .fenrus_launcher_override = fenrus_launcher_override,
        .fenrus_launcher_follows_shared_profile = false,
        .run_artifact_dir = run_dir,
        .restore_state_path = state_path,
        .default_profile = default_profile,
        .current_tab = 0,
        .current_session_chat_start_index = 0,
        .selected_agent_id = "erasmus",
        .selected_terminal_agent_id = "erasmus",
        .terminal_show_low_signal = false,
        .chat_input_text = {},
        .terminal_input_text = {},
        .current_phase_label = [] { return std::string("idle"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
        .resolve_agent_id_for_session = [](std::string_view session_id) {
            return std::string(session_id);
        },
    }, false);

    const json persisted = readJsonFileForTest(state_path);
    const auto runtime_liveness_path = std::filesystem::u8path(
        persisted["payload_sidecars"]["runtime_liveness_payload"].value("path", std::string{}));
    json runtime_liveness_payload = readJsonFileForTest(runtime_liveness_path);
    runtime_liveness_payload["phase"] = "idle";
    std::ofstream runtime_liveness_output(runtime_liveness_path, std::ios::binary | std::ios::trunc);
    ASSERT_TRUE(runtime_liveness_output.is_open());
    runtime_liveness_output << runtime_liveness_payload.dump(2);
    runtime_liveness_output.close();

    team_app::TeamWorkflowState refresh_wf;
    bool fallback_scanned = false;
    service.refreshRecentRestoreEntries({
        .wf = refresh_wf,
        .recent_restore_fallback_scanned = fallback_scanned,
        .derive_session_title = [](const std::string& task, const std::string&) {
            return task;
        },
    });

    const auto it = std::find_if(refresh_wf.recent_restore_entries.begin(),
                                 refresh_wf.recent_restore_entries.end(),
                                 [&](const team_app::RecentRestoreEntry& entry) {
                                     return entry.session_id == "sess-phase-merge-recent";
                                 });
    ASSERT_NE(it, refresh_wf.recent_restore_entries.end());
    EXPECT_EQ(it->phase, "validation");
}

TEST(SessionRestoreServiceTest,
     ReplayRestoreSessionsNormalizesFinishedValidationWithoutPendingResumesToComplete) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.run_mode = team_app::TeamRunMode::Simple;
    data.wf.phase = team_app::Phase::Validation;
    data.wf.validation_result = "VERDICT: PASS";
    data.wf.tree_agents = {
        {"erasmus", L"Erasmus", "leader", "done", {}},
        {"fenrus", L"Fenrus", "leader", "waiting", {}},
    };

    int parse_calls = 0;
    int ensure_calls = 0;
    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 0,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session = nullptr,
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task =
            [&parse_calls](std::string_view validation) {
                ++parse_calls;
                EXPECT_EQ(validation, "VERDICT: PASS");
                return std::string{};
            },
        .ensure_validation_follow_up_indicator =
            [&ensure_calls](std::string validation, std::string_view follow_up) {
                ++ensure_calls;
                EXPECT_TRUE(follow_up.empty());
                return validation + "\nFOLLOW_UP: NONE";
            },
    });

    EXPECT_TRUE(result.normalized_phase_on_restore);
    EXPECT_EQ(data.wf.phase, team_app::Phase::Complete);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "erasmus"), nullptr);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "fenrus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(data.wf.tree_agents, "erasmus")->status, "done");
    EXPECT_EQ(team_app::findTreeAgent(data.wf.tree_agents, "fenrus")->status, "complete");
    EXPECT_EQ(parse_calls, 1);
    EXPECT_EQ(ensure_calls, 1);
    EXPECT_EQ(data.wf.validation_result,
              "VERDICT: PASS\nFOLLOW_UP: NONE");
}

TEST(SessionRestoreServiceTest,
     ReplayRestoreSessionsReopensFailedSimpleValidationIntoPendingRework) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.run_mode = team_app::TeamRunMode::Simple;
    data.wf.phase = team_app::Phase::Complete;
    data.wf.simple_execution_agent = "erasmus";
    data.wf.simple_supervisor_agent = "fenrus";
    data.wf.synthesis_agent_id = "erasmus";
    data.wf.synthesis_result = "Initial result";
    data.wf.validation_result = "Missing artifact.\nVERDICT: FAIL\nFOLLOW_UP: NONE";
    data.wf.tree_agents = {
        {"erasmus", L"Erasmus", "leader", "complete", {}},
        {"fenrus", L"Fenrus", "leader", "complete", {}},
    };

    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 4242,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session = nullptr,
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task = parseValidationFollowUpTask,
        .ensure_validation_follow_up_indicator = ensureValidationFollowUpIndicator,
    });

    EXPECT_TRUE(result.normalized_phase_on_restore);
    EXPECT_EQ(data.wf.phase, team_app::Phase::Execution);
    EXPECT_TRUE(data.wf.validation_result.empty());
    ASSERT_TRUE(data.wf.pending_agent_resumes.contains("erasmus"));
    EXPECT_EQ(data.wf.pending_agent_resumes.at("erasmus").tag, "validation-rework-erasmus");
    EXPECT_EQ(data.wf.pending_agent_resumes.at("erasmus").queued_tick, 4242u);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "erasmus"), nullptr);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "fenrus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(data.wf.tree_agents, "erasmus")->status, "paused");
    EXPECT_EQ(team_app::findTreeAgent(data.wf.tree_agents, "fenrus")->status, "supervising");
}

TEST(SessionRestoreServiceTest, RefreshRecentRestoreEntriesKeepsDistinctSessionsWhenLivePathIsReused) {
    const auto dir = uniqueTempDir("wizard_session_restore_recent_archived");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto live_run_dir = dir / "_auto_console" / "runs";
    const auto live_state_path = live_run_dir / "session_restore.json";

    team_app::SessionRestoreService service;
    EmptyHost host;
    std::mutex chat_mutex;
    const std::map<std::string, LaunchProfile> agent_overrides;
    const std::optional<LaunchPreset> fenrus_launcher_override = std::nullopt;
    const LaunchProfile default_profile{};

    team_app::TeamWorkflowState mythos_wf;
    mythos_wf.session_id = "_auto_console_17568_20260421_140455";
    mythos_wf.current_task_utf8 = "Please study C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos";
    mythos_wf.session_title = "OpenMythos";
    mythos_wf.target_project_path = "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos";
    service.persistRestorableSessionState({
        .wf = mythos_wf,
        .host = host,
        .chat_mutex = chat_mutex,
        .agent_overrides = agent_overrides,
        .fenrus_launcher_override = fenrus_launcher_override,
        .fenrus_launcher_follows_shared_profile = false,
        .run_artifact_dir = live_run_dir,
        .restore_state_path = live_state_path,
        .default_profile = default_profile,
        .current_tab = 0,
        .current_session_chat_start_index = 0,
        .selected_agent_id = {},
        .selected_terminal_agent_id = {},
        .terminal_show_low_signal = false,
        .chat_input_text = {},
        .terminal_input_text = {},
        .current_phase_label = [] { return std::string("planning"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
        .resolve_agent_id_for_session = [](std::string_view session_id) {
            return std::string(session_id);
        },
    }, false);

    team_app::TeamWorkflowState newer_wf;
    newer_wf.session_id = "_auto_console_24864_20260421_153005";
    newer_wf.current_task_utf8 = "Hi";
    newer_wf.session_title = "Hi";
    newer_wf.target_project_path = "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus";
    service.persistRestorableSessionState({
        .wf = newer_wf,
        .host = host,
        .chat_mutex = chat_mutex,
        .agent_overrides = agent_overrides,
        .fenrus_launcher_override = fenrus_launcher_override,
        .fenrus_launcher_follows_shared_profile = false,
        .run_artifact_dir = live_run_dir,
        .restore_state_path = live_state_path,
        .default_profile = default_profile,
        .current_tab = 0,
        .current_session_chat_start_index = 0,
        .selected_agent_id = {},
        .selected_terminal_agent_id = {},
        .terminal_show_low_signal = false,
        .chat_input_text = {},
        .terminal_input_text = {},
        .current_phase_label = [] { return std::string("complete"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
        .resolve_agent_id_for_session = [](std::string_view session_id) {
            return std::string(session_id);
        },
    }, false);

    const json recent = readJsonFileForTest(dir / "recent_sessions.json");
    ASSERT_TRUE(recent.is_array());
    ASSERT_EQ(recent.size(), 2u);
    EXPECT_NE(recent[0].value("state_path", std::string{}),
              recent[1].value("state_path", std::string{}));
    EXPECT_NE(recent[0].value("run_dir", std::string{}),
              recent[1].value("run_dir", std::string{}));

    team_app::TeamWorkflowState refresh_wf;
    bool fallback_scanned = false;
    service.refreshRecentRestoreEntries({
        .wf = refresh_wf,
        .recent_restore_fallback_scanned = fallback_scanned,
        .derive_session_title = [](const std::string& task, const std::string&) {
            return task;
        },
    });

    ASSERT_EQ(refresh_wf.recent_restore_entries.size(), 2u);
    std::set<std::string> session_ids;
    for (const auto& entry : refresh_wf.recent_restore_entries) {
        session_ids.insert(entry.session_id);
        EXPECT_TRUE(std::filesystem::exists(entry.state_path));
    }
    EXPECT_EQ(session_ids.size(), 2u);
    EXPECT_TRUE(session_ids.contains(newer_wf.session_id));
    EXPECT_TRUE(session_ids.contains(mythos_wf.session_id));
    EXPECT_NE(refresh_wf.recent_restore_entries[0].state_path,
              refresh_wf.recent_restore_entries[1].state_path);
}

TEST(SessionRestoreServiceTest, RefreshRecentRestoreEntriesRepairsSharedLiveStatePathsToArchivedSnapshots) {
    const auto dir = uniqueTempDir("wizard_session_restore_recent_shared_path");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto live_run_dir = dir / "_auto_console" / "runs";
    const auto live_state_path = live_run_dir / "session_restore.json";

    team_app::SessionRestoreService service;
    EmptyHost host;
    std::mutex chat_mutex;
    const std::map<std::string, LaunchProfile> agent_overrides;
    const std::optional<LaunchPreset> fenrus_launcher_override = std::nullopt;
    const LaunchProfile default_profile{};

    const auto persist_session = [&](const std::string& session_id,
                                     const std::string& task,
                                     const std::string& title,
                                     const std::string& project_path,
                                     team_app::Phase phase) {
        team_app::TeamWorkflowState wf;
        wf.session_id = session_id;
        wf.phase = phase;
        wf.current_task_utf8 = task;
        wf.session_title = title;
        wf.target_project_path = project_path;
        service.persistRestorableSessionState({
            .wf = wf,
            .host = host,
            .chat_mutex = chat_mutex,
            .agent_overrides = agent_overrides,
            .fenrus_launcher_override = fenrus_launcher_override,
            .fenrus_launcher_follows_shared_profile = false,
            .run_artifact_dir = live_run_dir,
            .restore_state_path = live_state_path,
            .default_profile = default_profile,
            .current_tab = 0,
            .current_session_chat_start_index = 0,
            .selected_agent_id = {},
            .selected_terminal_agent_id = {},
            .terminal_show_low_signal = false,
            .chat_input_text = {},
            .terminal_input_text = {},
            .current_phase_label = [phase] {
                return phase == team_app::Phase::Execution ? std::string("execution")
                                                           : std::string("planning");
            },
            .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
            .resolve_agent_id_for_session = [](std::string_view session_id) {
                return std::string(session_id);
            },
        }, false);
    };

    persist_session("_auto_console_7580_20260421_174514",
                    "Please study C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos",
                    "OpenMythos",
                    "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos",
                    team_app::Phase::Planning);
    persist_session("_auto_console_16960_20260421_160445",
                    "Please study C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos",
                    "OpenMythos",
                    "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos",
                    team_app::Phase::Execution);

    json recent = readJsonFileForTest(dir / "recent_sessions.json");
    ASSERT_TRUE(recent.is_array());
    ASSERT_EQ(recent.size(), 2u);
    for (auto& item : recent) {
        item["state_path"] = live_state_path.string();
        item["run_dir"] = live_run_dir.string();
    }
    {
        std::ofstream output(dir / "recent_sessions.json", std::ios::binary | std::ios::trunc);
        ASSERT_TRUE(output.is_open());
        output << recent.dump(2);
    }

    team_app::TeamWorkflowState refresh_wf;
    bool fallback_scanned = false;
    service.refreshRecentRestoreEntries({
        .wf = refresh_wf,
        .recent_restore_fallback_scanned = fallback_scanned,
        .derive_session_title = [](const std::string& task, const std::string&) {
            return task;
        },
    });

    ASSERT_EQ(refresh_wf.recent_restore_entries.size(), 2u);
    for (const auto& entry : refresh_wf.recent_restore_entries) {
        EXPECT_NE(entry.state_path, live_state_path);
        EXPECT_NE(entry.run_dir, live_run_dir);
        EXPECT_NE(entry.state_path.string().find(entry.session_id), std::string::npos);
        EXPECT_TRUE(std::filesystem::exists(entry.state_path));
    }
}

TEST(SessionRestoreServiceTest, RefreshRecentRestoreEntriesRepairsMissingArchivedMainStateFromSidecars) {
    const auto dir = uniqueTempDir("wizard_session_restore_recent_repair");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto live_run_dir = dir / "_auto_console" / "runs";
    const auto live_state_path = live_run_dir / "session_restore.json";

    team_app::SessionRestoreService service;
    EmptyHost host;
    std::mutex chat_mutex;
    const std::map<std::string, LaunchProfile> agent_overrides;
    const std::optional<LaunchPreset> fenrus_launcher_override = std::nullopt;
    const LaunchProfile default_profile{};

    team_app::TeamWorkflowState wf;
    wf.session_id = "_auto_console_16960_20260421_160445";
    wf.phase = team_app::Phase::Execution;
    wf.current_task_utf8 = "Please study C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos";
    wf.session_title = "OpenMythos";
    wf.target_project_path = "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos";
    wf.pending_agent_resumes["erasmus"] = team_app::PendingResume{
        .prompt = "resume prompt",
        .tag = "validation-rework-erasmus",
        .detail = "resume detail",
        .automatic_retry = true,
        .queued_tick = 1,
    };
    wf.chat_lines.push_back({L"Erasmus", L"Chat survives in sidecars", 0u, false});
    wf.tree_agents = {
        {"erasmus", L"Erasmus", "leader", "working", {}},
        {"fenrus", L"Fenrus", "leader", "supervising", {}},
    };

    service.persistRestorableSessionState({
        .wf = wf,
        .host = host,
        .chat_mutex = chat_mutex,
        .agent_overrides = agent_overrides,
        .fenrus_launcher_override = fenrus_launcher_override,
        .fenrus_launcher_follows_shared_profile = false,
        .run_artifact_dir = live_run_dir,
        .restore_state_path = live_state_path,
        .default_profile = default_profile,
        .current_tab = 0,
        .current_session_chat_start_index = 0,
        .selected_agent_id = "erasmus",
        .selected_terminal_agent_id = "erasmus",
        .terminal_show_low_signal = false,
        .chat_input_text = {},
        .terminal_input_text = {},
        .current_phase_label = [] { return std::string("execution"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
        .resolve_agent_id_for_session = [](std::string_view session_id) {
            return std::string(session_id);
        },
    }, false);

    const json recent_before = readJsonFileForTest(dir / "recent_sessions.json");
    ASSERT_TRUE(recent_before.is_array());
    ASSERT_EQ(recent_before.size(), 1u);
    const auto archived_state_path = std::filesystem::u8path(
        recent_before[0].value("state_path", std::string{}));
    ASSERT_FALSE(archived_state_path.empty());
    ASSERT_TRUE(std::filesystem::exists(archived_state_path));

    std::filesystem::remove(archived_state_path);
    ASSERT_FALSE(std::filesystem::exists(archived_state_path));
    ASSERT_TRUE(std::filesystem::exists(
        archived_state_path.parent_path() / "session_restore.pending_resumes_payload.json"));

    team_app::TeamWorkflowState refresh_wf;
    bool fallback_scanned = false;
    service.refreshRecentRestoreEntries({
        .wf = refresh_wf,
        .recent_restore_fallback_scanned = fallback_scanned,
        .derive_session_title = [](const std::string& task, const std::string&) {
            return task;
        },
    });

    ASSERT_TRUE(std::filesystem::exists(archived_state_path));
    ASSERT_EQ(refresh_wf.recent_restore_entries.size(), 1u);
    EXPECT_EQ(refresh_wf.recent_restore_entries[0].phase, "execution");
    EXPECT_EQ(refresh_wf.recent_restore_entries[0].project_path,
              "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos");

    const auto restored = service.loadRestoreState({
        .state_path = archived_state_path,
        .fallback_session_id = "fallback-repair",
        .current_tick_ms = 12345,
        .erana_enabled = false,
        .derive_session_title = {},
        .launch_profile_from_json = [](const json&) { return LaunchProfile{}; },
        .is_recoverable_failed_turn = [](std::string_view) { return false; },
    });
    ASSERT_TRUE(restored.has_value());
    EXPECT_EQ(restored->wf.phase, team_app::Phase::Execution);
    ASSERT_TRUE(restored->wf.pending_agent_resumes.contains("erasmus"));
    EXPECT_EQ(restored->wf.pending_agent_resumes.at("erasmus").tag, "validation-rework-erasmus");
}

TEST(SessionRestoreServiceTest, PersistRestorableSessionStateKeepsArchivedSessionsBeyondRecentIndexCap) {
    const auto dir = uniqueTempDir("wizard_session_restore_archive_cap");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto live_run_dir = dir / "_auto_console" / "runs";
    const auto live_state_path = live_run_dir / "session_restore.json";

    team_app::SessionRestoreService service;
    EmptyHost host;
    std::mutex chat_mutex;
    const std::map<std::string, LaunchProfile> agent_overrides;
    const std::optional<LaunchPreset> fenrus_launcher_override = std::nullopt;
    const LaunchProfile default_profile{};

    const auto persist_session = [&](int index) {
        team_app::TeamWorkflowState wf;
        wf.session_id = "session-" + std::to_string(index);
        wf.phase = team_app::Phase::Planning;
        wf.current_task_utf8 = "Task " + std::to_string(index);
        wf.session_title = "Session " + std::to_string(index);
        wf.target_project_path = "C:\\repo\\project-" + std::to_string(index);
        service.persistRestorableSessionState({
            .wf = wf,
            .host = host,
            .chat_mutex = chat_mutex,
            .agent_overrides = agent_overrides,
            .fenrus_launcher_override = fenrus_launcher_override,
            .fenrus_launcher_follows_shared_profile = false,
            .run_artifact_dir = live_run_dir,
            .restore_state_path = live_state_path,
            .default_profile = default_profile,
            .current_tab = 0,
            .current_session_chat_start_index = 0,
            .selected_agent_id = {},
            .selected_terminal_agent_id = {},
            .terminal_show_low_signal = false,
            .chat_input_text = {},
            .terminal_input_text = {},
            .current_phase_label = [] { return std::string("planning"); },
            .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
            .resolve_agent_id_for_session = [](std::string_view session_id) {
                return std::string(session_id);
            },
        }, false);
        const auto archived_state_path =
            dir / ("session_session-" + std::to_string(index)) / "session_restore.json";
        EXPECT_TRUE(std::filesystem::exists(archived_state_path)) << archived_state_path.string();
    };

    for (int index = 1; index <= 22; ++index) {
        persist_session(index);
    }

    const auto archived_state_path = dir / "session_session-1" / "session_restore.json";
    EXPECT_TRUE(std::filesystem::exists(archived_state_path));

    json recent = readJsonFileForTest(dir / "recent_sessions.json");
    ASSERT_TRUE(recent.is_array());
    json trimmed = json::array();
    for (const auto& item : recent) {
        if (item.value("session_id", std::string{}) == "session-1") {
            continue;
        }
        trimmed.push_back(item);
        if (trimmed.size() >= 5) {
            break;
        }
    }
    {
        std::ofstream output(dir / "recent_sessions.json", std::ios::binary | std::ios::trunc);
        ASSERT_TRUE(output.is_open());
        output << trimmed.dump(2);
    }

    const json trimmed_recent = readJsonFileForTest(dir / "recent_sessions.json");
    EXPECT_FALSE(std::any_of(trimmed_recent.begin(),
                             trimmed_recent.end(),
                             [](const json& item) {
                                 return item.value("session_id", std::string{}) == "session-1";
                             }));
    EXPECT_EQ(service.resolveRestoreStatePath("session-1"), archived_state_path);
}

TEST(SessionRestoreServiceTest, FindRestoreEntryFindsArchivedSessionOutsideRecentList) {
    const auto dir = uniqueTempDir("wizard_session_restore_find_archived");
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", dir.string());
    const auto archived_run_dir = dir / "session__auto_console_42_20260421_200000";
    std::filesystem::create_directories(archived_run_dir);
    const auto archived_state_path = archived_run_dir / "session_restore.json";

    const json archived_state = {
        {"session_id", "_auto_console_42_20260421_200000"},
        {"session_title", "Lost but archived"},
        {"current_task", "Recover the archived session by id."},
        {"target_project_path", "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos"},
        {"phase", "planning"},
        {"saved_at", "20260421_200000"},
    };
    std::ofstream output(archived_state_path, std::ios::binary);
    ASSERT_TRUE(output.is_open());
    output << archived_state.dump(2);
    output.close();

    team_app::SessionRestoreService service;
    const auto found = service.findRestoreEntry("_auto_console_42_20260421_200000");
    ASSERT_TRUE(found.has_value());
    EXPECT_EQ(found->session_id, "_auto_console_42_20260421_200000");
    EXPECT_EQ(found->session_title, "Lost but archived");
    EXPECT_EQ(found->state_path, archived_state_path);
    EXPECT_EQ(service.resolveRestoreStatePath("_auto_console_42_20260421_200000"), archived_state_path);
}

TEST(SessionRestoreServiceTest, SnapshotUsesBeaconInstanceIdsForSelfAndActiveInstances) {
    const auto temp_root = uniqueTempDir("wizard_session_restore_beacon");
    const ScopedEnvVar tmpdir_env("TMPDIR", temp_root.string());
    const ScopedEnvVar tmp_env("TMP", temp_root.string());
    const ScopedEnvVar temp_env("TEMP", temp_root.string());

    const auto beacon_dir = temp_root / "wizard_team_app";
    std::filesystem::create_directories(beacon_dir);
    const auto beacon_path = beacon_dir / "active_instances.json";

    const unsigned int self_pid = team_app::currentProcessIdPortable();
    const json beacon = json::array({
        {
            {"instance_id", "wizard_team_app_mac_self_123"},
            {"session_id", "sess-self"},
            {"pid", self_pid},
            {"hwnd", 44},
            {"started_at", 12345},
            {"cmd_path", "/tmp/self-cmd.json"},
            {"resp_path", "/tmp/self-resp.jsonl"},
            {"events_path", "/tmp/self-events.jsonl"},
            {"run_artifact_dir", "/tmp/self-run"},
            {"artifact_dir", "/tmp/self-artifacts"}
        }
    });
    {
        std::ofstream out(beacon_path);
        ASSERT_TRUE(out.good());
        out << beacon.dump(2);
    }

    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState wf;
    wf.session_id = "sess-self";
    wf.current_task_utf8 = "Inspect live state";
    wf.session_title = "Live Session";
    wf.startup_tick = 11;
    wf.last_activity_tick = 22;

    EmptyHost host;
    const json actual = json::parse(service.buildSnapshot({
        .wf = wf,
        .host = host,
        .hwnd_value = 44,
        .current_tab = 0,
        .phase_label = "execution",
        .prompt_text = "Prompt",
        .window_title = "Wizard Team App",
        .automation_prefix = "wizard_team_app_mac",
        .artifact_dir = std::filesystem::path("/tmp/self-artifacts"),
        .automation_cmd_path = std::filesystem::path("/tmp/self-cmd.json"),
        .automation_resp_path = std::filesystem::path("/tmp/self-resp.jsonl"),
        .run_artifact_dir = std::filesystem::path("/tmp/self-run"),
        .run_log_path = std::filesystem::path("/tmp/self-run/log.jsonl"),
        .restore_state_path = std::filesystem::path("/tmp/self-run/session_restore.json"),
        .default_profile = LaunchProfile{.preset = LaunchPreset::Codex},
        .profile_for_agent = [](const std::string&) { return LaunchProfile{}; },
        .provider_for_agent = [](const std::string&, const LaunchProfile&) { return std::string("unused"); },
        .status_reason_for_agent = [](const std::string&) { return std::string("unused"); },
        .approval_state_for_agent = [](const std::string&) { return std::string("unused"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
    }));

    EXPECT_EQ(actual.value("instance_id", std::string{}), "wizard_team_app_mac_self_123");
    ASSERT_TRUE(actual.contains("process_identity"));
    ASSERT_TRUE(actual["process_identity"].is_object());
    EXPECT_EQ(actual["process_identity"].value("instance_id", std::string{}),
              "wizard_team_app_mac_self_123");
    ASSERT_TRUE(actual.contains("active_instances"));
    ASSERT_TRUE(actual["active_instances"].is_array());
    ASSERT_EQ(actual["active_instances"].size(), 1u);
    EXPECT_EQ(actual["active_instances"][0].value("instance_id", std::string{}),
              "wizard_team_app_mac_self_123");
    EXPECT_EQ(actual["active_instances"][0].value("session_id", std::string{}), "sess-self");
    EXPECT_TRUE(actual["active_instances"][0].value("is_self", false));

    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
}

TEST(SessionRestoreServiceTest, BuildSnapshotUsesStatusOverrideForLeaderExecutionView) {
    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState wf;
    wf.run_mode = team_app::TeamRunMode::Full;
    wf.phase = team_app::Phase::Execution;
    wf.workers_launched = true;
    wf.active_worker_count = 2;
    wf.session_id = "sess-override";
    wf.current_task_utf8 = "Inspect live state";
    wf.tree_agents = {
        {"erasmus", L"Erasmus", "leader", "waiting", {
            {"worker-1", L"Worker 1", "worker", "working", {}},
            {"worker-2", L"Worker 2", "worker", "working", {}},
        }},
        {"fenrus", L"Fenrus", "leader", "waiting", {}},
    };

    EmptyHost host;
    const json actual = json::parse(service.buildSnapshot({
        .wf = wf,
        .host = host,
        .hwnd_value = 44,
        .current_tab = 0,
        .phase_label = "execution",
        .prompt_text = "Prompt",
        .window_title = "Wizard Team App",
        .automation_prefix = "wizard_team_app_status_override",
        .artifact_dir = std::filesystem::path("/tmp/status-override-artifacts"),
        .automation_cmd_path = std::filesystem::path("/tmp/status-override-cmd.json"),
        .automation_resp_path = std::filesystem::path("/tmp/status-override-resp.jsonl"),
        .run_artifact_dir = std::filesystem::path("/tmp/status-override-run"),
        .run_log_path = std::filesystem::path("/tmp/status-override-run/log.jsonl"),
        .restore_state_path = std::filesystem::path("/tmp/status-override-run/session_restore.json"),
        .default_profile = LaunchProfile{.preset = LaunchPreset::Codex},
        .status_for_agent = [](const std::string& agent_id, const std::string& fallback) {
            if (agent_id == "erasmus" || agent_id == "fenrus") {
                return std::string("supervising");
            }
            return fallback;
        },
        .profile_for_agent = [](const std::string&) { return LaunchProfile{}; },
        .provider_for_agent = [](const std::string&, const LaunchProfile&) { return std::string("unused"); },
        .status_reason_for_agent = [](const std::string& agent_id) {
            if (agent_id == "erasmus" || agent_id == "fenrus") {
                return std::string("overseeing active worker lanes");
            }
            return std::string("unused");
        },
        .approval_state_for_agent = [](const std::string&) { return std::string("unused"); },
        .launch_profile_to_json = [](const LaunchProfile&) { return json::object(); },
    }));

    const auto& statuses = actual.at("agent_status_by_agent");
    const auto& reasons = actual.at("agent_status_reason_by_agent");
    EXPECT_EQ(statuses.at("erasmus"), "supervising");
    EXPECT_EQ(statuses.at("fenrus"), "supervising");
    EXPECT_EQ(statuses.at("worker-1"), "working");
    EXPECT_EQ(statuses.at("worker-2"), "working");
    EXPECT_EQ(reasons.at("erasmus"), "overseeing active worker lanes");
    EXPECT_EQ(reasons.at("fenrus"), "overseeing active worker lanes");
}

TEST(SessionRestoreServiceTest, ReplayRestoreSessionsSynthesizesPendingResumesAndNormalizesPhase) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.run_mode = team_app::TeamRunMode::Full;
    data.wf.phase = team_app::Phase::Validation;
    data.wf.workers_launched = true;
    data.wf.active_worker_count = 2;
    data.wf.workers_done = 0;
    data.wf.oversight_round = 4;
    data.wf.synthesis_result = "old synthesis";
    data.wf.validation_result.clear();
    data.wf.worker_finished["worker-1"] = true;
    data.wf.worker_finished["worker-2"] = false;
    data.wf.tree_agents = {
        {"erasmus", L"Erasmus", "leader", "working", {}},
        {"worker-2", L"Worker 2", "worker", "working", {}},
    };
    data.session_states = {
        json{
            {"id", "worker-2-session"},
            {"current_run_task",
             {
                 {"prompt", "continue implementation"},
                 {"tag", "worker-step"},
             }},
        },
    };

    int restored_session_count = 0;
    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 777,
        .restore_runtime_session =
            [&restored_session_count](const nlohmann::json& state) {
                ++restored_session_count;
                return state.value("id", std::string{});
            },
        .resolve_agent_id_for_session =
            [](std::string_view process_id) {
                if (process_id == "worker-2-session") {
                    return std::string("worker-2");
                }
                return std::string(process_id);
            },
        .is_recoverable_failed_turn = [](std::string_view) { return false; },
        .parse_validation_follow_up_task = [](std::string_view) { return std::string{}; },
        .ensure_validation_follow_up_indicator =
            [](std::string validation, std::string_view) { return validation; },
    });

    EXPECT_EQ(restored_session_count, 1);
    EXPECT_TRUE(result.normalized_phase_on_restore);
    EXPECT_TRUE(result.restored_follow_up_task.empty());
    EXPECT_EQ(data.wf.phase, team_app::Phase::Execution);
    EXPECT_EQ(data.wf.workers_done, 1);
    EXPECT_EQ(data.wf.oversight_round, 0);
    EXPECT_TRUE(data.wf.synthesis_result.empty());
    EXPECT_TRUE(data.wf.validation_result.empty());
    ASSERT_TRUE(data.wf.pending_agent_resumes.contains("worker-2"));
    EXPECT_EQ(data.wf.pending_agent_resumes.at("worker-2").prompt, "continue implementation");
    EXPECT_EQ(data.wf.pending_agent_resumes.at("worker-2").queued_tick, 777u);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "worker-2"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(data.wf.tree_agents, "worker-2")->status, "paused");
}

TEST(SessionRestoreServiceTest, ReplayRestoreSessionsRepairsMissingPlannedWorkersFromWorkflowGraph) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.run_mode = team_app::TeamRunMode::Full;
    data.wf.phase = team_app::Phase::Execution;
    data.wf.plan_review_pending = true;
    data.wf.active_plan_draft = team_app::PlanDraft{
        .id = "plan-1",
        .worker_count = 2,
        .workstream_ids = {"workstream-1", "workstream-2"},
        .plan_text = "WORKER_COUNT: 2",
    };
    data.wf.tree_agents = {
        {"erasmus", L"Erasmus", "leader", "working", {}},
        {"fenrus", L"Fenrus", "leader", "waiting", {}},
    };

    team_app::Workstream worker_one;
    worker_one.id = "workstream-1";
    worker_one.agent_id = "worker-1";
    worker_one.meta.status = "working";
    data.wf.workstreams[worker_one.id] = worker_one;

    team_app::Workstream worker_two;
    worker_two.id = "workstream-2";
    worker_two.agent_id = "worker-2";
    worker_two.meta.status = "pending_schedule";
    data.wf.workstreams[worker_two.id] = worker_two;

    team_app::TaskNode worker_two_task;
    worker_two_task.id = "task-2";
    worker_two_task.agent_id = "worker-2";
    worker_two_task.meta.status = "pending_schedule";
    data.wf.task_nodes[worker_two_task.id] = worker_two_task;

    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 0,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session = nullptr,
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task = nullptr,
        .ensure_validation_follow_up_indicator = nullptr,
    });

    EXPECT_FALSE(result.normalized_phase_on_restore);
    const team_app::TreeAgent* erasmus = team_app::findTreeAgent(data.wf.tree_agents, "erasmus");
    ASSERT_NE(erasmus, nullptr);
    ASSERT_EQ(erasmus->children.size(), 2u);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "worker-1"), nullptr);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "worker-2"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(data.wf.tree_agents, "worker-1")->status, "working");
    EXPECT_EQ(team_app::findTreeAgent(data.wf.tree_agents, "worker-2")->status, "waiting");
}

TEST(SessionRestoreServiceTest, ReplayRestoreSessionsNormalizesInterruptedFullPlanBackToPlanning) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.run_mode = team_app::TeamRunMode::Full;
    data.wf.phase = team_app::Phase::Execution;
    data.wf.plan_review_pending = true;
    data.wf.workers_launched = false;
    data.wf.pending_agent_resumes["erasmus"] = {
        .prompt = "finish the plan",
        .tag = "erasmus-plan-1",
        .detail = "restore and continue",
        .automatic_retry = true,
        .queued_tick = 123,
    };
    data.wf.active_plan_draft = team_app::PlanDraft{
        .id = "plan-1",
        .meta = {.status = "pending_review"},
        .worker_count = 2,
        .workstream_ids = {"workstream-1", "workstream-2"},
        .plan_text = "WORKER_COUNT: 2",
    };
    data.wf.tree_agents = {
        {"erasmus", L"Erasmus", "leader", "working", {
            {"worker-1", L"Worker 1", "worker", "waiting", {}},
            {"worker-2", L"Worker 2", "worker", "waiting", {}},
        }},
        {"fenrus", L"Fenrus", "leader", "supervising", {}},
    };

    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 0,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session = nullptr,
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task = nullptr,
        .ensure_validation_follow_up_indicator = nullptr,
    });

    EXPECT_FALSE(result.normalized_phase_on_restore);
    EXPECT_EQ(data.wf.phase, team_app::Phase::Planning);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "erasmus"), nullptr);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "fenrus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(data.wf.tree_agents, "erasmus")->status, "paused");
    EXPECT_EQ(team_app::findTreeAgent(data.wf.tree_agents, "fenrus")->status, "waiting");
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "worker-1"), nullptr);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "worker-2"), nullptr);
}

TEST(SessionRestoreServiceTest, ReplayRestoreSessionsNormalizesInterruptedFenrusPlanReviewBackToPlanning) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.run_mode = team_app::TeamRunMode::Full;
    data.wf.phase = team_app::Phase::Execution;
    data.wf.plan_review_pending = true;
    data.wf.workers_launched = false;
    data.wf.pending_agent_resumes["fenrus"] = {
        .prompt = "review the plan",
        .tag = "fenrus-review-1",
        .detail = "restore and continue",
        .automatic_retry = true,
        .queued_tick = 123,
    };
    data.wf.active_plan_draft = team_app::PlanDraft{
        .id = "plan-1",
        .meta = {.status = "pending_review"},
        .worker_count = 0,
        .workstream_ids = {},
        .plan_text = "TEAM_COMPOSITION: PEER",
    };
    data.wf.tree_agents = {
        {"erasmus", L"Erasmus", "leader", "done", {}},
        {"fenrus", L"Fenrus", "leader", "supervising", {}},
    };

    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 0,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session = nullptr,
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task = nullptr,
        .ensure_validation_follow_up_indicator = nullptr,
    });

    EXPECT_FALSE(result.normalized_phase_on_restore);
    EXPECT_EQ(data.wf.phase, team_app::Phase::Planning);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "erasmus"), nullptr);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "fenrus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(data.wf.tree_agents, "erasmus")->status, "awaiting_review");
    EXPECT_EQ(team_app::findTreeAgent(data.wf.tree_agents, "fenrus")->status, "reviewing");
}

TEST(SessionRestoreServiceTest, ReplayRestoreSessionsNormalizesFenrusRequestedPlanAdjustBackToPlanning) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.run_mode = team_app::TeamRunMode::Full;
    data.wf.phase = team_app::Phase::Execution;
    data.wf.plan_review_pending = true;
    data.wf.workers_launched = false;
    data.wf.pending_agent_resumes["erasmus"] = {
        .prompt = "revise the plan",
        .tag = "erasmus-adjust-1",
        .detail = "restore and continue",
        .automatic_retry = true,
        .queued_tick = 123,
    };
    data.wf.active_plan_draft = team_app::PlanDraft{
        .id = "plan-1",
        .meta = {.status = "pending_review"},
        .worker_count = 0,
        .workstream_ids = {},
        .plan_text = "TEAM_COMPOSITION: PEER",
    };
    data.wf.tree_agents = {
        {"erasmus", L"Erasmus", "leader", "working", {}},
        {"fenrus", L"Fenrus", "leader", "done", {}},
    };

    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 0,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session = nullptr,
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task = nullptr,
        .ensure_validation_follow_up_indicator = nullptr,
    });

    EXPECT_FALSE(result.normalized_phase_on_restore);
    EXPECT_EQ(data.wf.phase, team_app::Phase::Planning);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "erasmus"), nullptr);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "fenrus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(data.wf.tree_agents, "erasmus")->status, "paused");
    EXPECT_EQ(team_app::findTreeAgent(data.wf.tree_agents, "fenrus")->status, "waiting");
}

TEST(SessionRestoreServiceTest, ReplayRestoreSessionsExtractsCompletedRestoreFollowUpTask) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.phase = team_app::Phase::Complete;
    data.wf.validation_result = "VERDICT: PASS";

    int parse_calls = 0;
    int ensure_calls = 0;
    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 0,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session = nullptr,
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task =
            [&parse_calls](std::string_view validation) {
                ++parse_calls;
                EXPECT_EQ(validation, "VERDICT: PASS");
                return std::string("status after restore");
            },
        .ensure_validation_follow_up_indicator =
            [&ensure_calls](std::string validation, std::string_view follow_up) {
                ++ensure_calls;
                EXPECT_EQ(validation, "VERDICT: PASS");
                EXPECT_EQ(follow_up, "status after restore");
                return validation + "\nFOLLOW_UP: " + std::string(follow_up);
            },
    });

    EXPECT_EQ(parse_calls, 1);
    EXPECT_EQ(ensure_calls, 1);
    EXPECT_EQ(result.restored_follow_up_task, "status after restore");
    EXPECT_EQ(data.wf.validation_result,
              "VERDICT: PASS\nFOLLOW_UP: status after restore");
}

TEST(SessionRestoreServiceTest, ReplayRestoreSessionsNormalizesCompletedRestoreWithoutFollowUpTask) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.phase = team_app::Phase::Complete;
    data.wf.validation_result = "VERDICT: PASS";

    int parse_calls = 0;
    int ensure_calls = 0;
    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 0,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session = nullptr,
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task =
            [&parse_calls](std::string_view validation) {
                ++parse_calls;
                EXPECT_EQ(validation, "VERDICT: PASS");
                return std::string{};
            },
        .ensure_validation_follow_up_indicator =
            [&ensure_calls](std::string validation, std::string_view follow_up) {
                ++ensure_calls;
                EXPECT_EQ(validation, "VERDICT: PASS");
                EXPECT_TRUE(follow_up.empty());
                return validation + "\nFOLLOW_UP: NONE";
            },
    });

    EXPECT_EQ(parse_calls, 1);
    EXPECT_EQ(ensure_calls, 1);
    EXPECT_TRUE(result.restored_follow_up_task.empty());
    EXPECT_EQ(data.wf.validation_result,
              "VERDICT: PASS\nFOLLOW_UP: NONE");
}

TEST(SessionRestoreServiceTest, ReplayRestoreSessionsNormalizesFinishedValidationThenParsesFollowUp) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.phase = team_app::Phase::Validation;
    data.wf.validation_result = "VERDICT: PASS";

    int parse_calls = 0;
    int ensure_calls = 0;
    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 0,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session = nullptr,
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task =
            [&parse_calls](std::string_view) {
                ++parse_calls;
                return std::string("status after restore");
            },
        .ensure_validation_follow_up_indicator =
            [&ensure_calls](std::string validation, std::string_view follow_up) {
                ++ensure_calls;
                return validation + "\nFOLLOW_UP: " + std::string(follow_up);
            },
    });

    EXPECT_TRUE(result.normalized_phase_on_restore);
    EXPECT_EQ(data.wf.phase, team_app::Phase::Complete);
    EXPECT_EQ(parse_calls, 1);
    EXPECT_EQ(ensure_calls, 1);
    EXPECT_EQ(result.restored_follow_up_task, "status after restore");
    EXPECT_EQ(data.wf.validation_result,
              "VERDICT: PASS\nFOLLOW_UP: status after restore");
}

TEST(SessionRestoreServiceTest, ReplayRestoreSessionsRecoversConcreteFollowUpTaskFromValidationSummary) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.phase = team_app::Phase::Complete;
    data.wf.validation_result =
        "VERDICT: PASS\n"
        "FOLLOW_UP: status after restore";

    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 0,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session = nullptr,
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task = parseValidationFollowUpTask,
        .ensure_validation_follow_up_indicator = ensureValidationFollowUpIndicator,
    });

    EXPECT_EQ(result.restored_follow_up_task, "status after restore");
    EXPECT_EQ(data.wf.validation_result,
              "VERDICT: PASS\n"
              "FOLLOW_UP: status after restore");
}

TEST(SessionRestoreServiceTest,
     ReplayRestoreSessionsRecoversConcreteFollowUpTaskFromPipeDelimitedValidationSummary) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.phase = team_app::Phase::Complete;
    data.wf.validation_result =
        "VERDICT: PASS\n"
        "FOLLOW_UP | status after restore";

    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 0,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session = nullptr,
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task = parseValidationFollowUpTask,
        .ensure_validation_follow_up_indicator = ensureValidationFollowUpIndicator,
    });

    EXPECT_EQ(result.restored_follow_up_task, "status after restore");
    EXPECT_EQ(data.wf.validation_result,
              "VERDICT: PASS\n"
              "FOLLOW_UP | status after restore");
}

TEST(SessionRestoreServiceTest, ReplayRestoreSessionsNormalizesCompletedValidationWithoutFollowUpTask) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.phase = team_app::Phase::Complete;
    data.wf.validation_result = "VERDICT: PASS";

    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 0,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session = nullptr,
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task = parseValidationFollowUpTask,
        .ensure_validation_follow_up_indicator = ensureValidationFollowUpIndicator,
    });

    EXPECT_TRUE(result.restored_follow_up_task.empty());
    EXPECT_EQ(data.wf.validation_result,
              "VERDICT: PASS\n"
              "FOLLOW_UP: NONE");
}

TEST(SessionRestoreServiceTest,
     ReplayRestoreSessionsReopensCompletedRunWhenArchivedValidationHasNoExplicitPassVerdict) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.phase = team_app::Phase::Complete;
    data.wf.run_mode = team_app::TeamRunMode::Simple;
    data.wf.simple_execution_agent = "erasmus";
    data.wf.simple_supervisor_agent = "fenrus";
    data.wf.synthesis_agent_id = "erasmus";
    data.wf.validation_agent_id = "fenrus";
    data.wf.synthesis_result = "Partial note.";
    data.wf.last_completed_response["erasmus"] = "Partial note.";
    data.wf.last_completed_response["fenrus"] =
        "I reviewed the result and it is still incomplete.\n"
        "FOLLOW_UP: NONE";
    data.wf.tree_agents = {
        {"erasmus", L"Erasmus", "leader", "complete", {}},
        {"fenrus", L"Fenrus", "leader", "complete", {}},
    };

    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 12345,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session = nullptr,
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task = parseValidationFollowUpTask,
        .ensure_validation_follow_up_indicator = ensureValidationFollowUpIndicator,
    });

    EXPECT_TRUE(result.normalized_phase_on_restore);
    EXPECT_EQ(data.wf.phase, team_app::Phase::Execution);
    ASSERT_TRUE(data.wf.pending_agent_resumes.contains("erasmus"));
    EXPECT_EQ(data.wf.pending_agent_resumes["erasmus"].tag, "validation-rework-erasmus");
    EXPECT_TRUE(data.wf.validation_result.empty());
}

TEST(SessionRestoreServiceTest,
     ReplayRestoreSessionsReopensCompletedRunWhenValidationResultHasNoExplicitPassVerdict) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.phase = team_app::Phase::Complete;
    data.wf.run_mode = team_app::TeamRunMode::Simple;
    data.wf.simple_execution_agent = "erasmus";
    data.wf.simple_supervisor_agent = "fenrus";
    data.wf.synthesis_agent_id = "erasmus";
    data.wf.validation_agent_id = "fenrus";
    data.wf.synthesis_result = "Executor draft that still needs revision.";
    data.wf.validation_result =
        "Using `review-to-findings` for this turn because the task is to validate a repo-grounded assessment.\n"
        "The produced artifacts are still incomplete and need a rework pass before the run can finish.\n"
        "FOLLOW_UP: NONE";
    data.wf.last_completed_response["erasmus"] = data.wf.synthesis_result;
    data.wf.tree_agents = {
        {"erasmus", L"Erasmus", "leader", "complete", {}},
        {"fenrus", L"Fenrus", "leader", "complete", {}},
    };

    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 12345,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session = nullptr,
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task = parseValidationFollowUpTask,
        .ensure_validation_follow_up_indicator = ensureValidationFollowUpIndicator,
    });

    EXPECT_TRUE(result.normalized_phase_on_restore);
    EXPECT_EQ(data.wf.phase, team_app::Phase::Execution);
    ASSERT_TRUE(data.wf.pending_agent_resumes.contains("erasmus"));
    EXPECT_EQ(data.wf.pending_agent_resumes["erasmus"].tag, "validation-rework-erasmus");
    EXPECT_TRUE(data.wf.validation_result.empty());
}

TEST(SessionRestoreServiceTest,
     ReplayRestoreSessionsRestoresRecoverableFailedRunWithoutChangingCompletedStatus) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.tree_agents = {
        {"worker-3", L"Worker 3", "worker", "done", {}},
    };
    data.session_states = {
        json{
            {"id", "worker-3-session"},
            {"failed_run",
             {
                 {"prompt", "status after restore"},
                 {"tag", "follow-up"},
                 {"detail", "connection dropped while applying restore follow-up"},
                 {"likely_transient", false},
             }},
        },
    };

    const auto result = service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 4321,
        .restore_runtime_session = nullptr,
        .resolve_agent_id_for_session =
            [](std::string_view process_id) {
                if (process_id == "worker-3-session") {
                    return std::string("worker-3");
                }
                return std::string(process_id);
            },
        .is_recoverable_failed_turn =
            [](std::string_view detail) {
                return detail.find("restore follow-up") != std::string_view::npos;
            },
        .parse_validation_follow_up_task = parseValidationFollowUpTask,
        .ensure_validation_follow_up_indicator = ensureValidationFollowUpIndicator,
    });

    EXPECT_FALSE(result.normalized_phase_on_restore);
    EXPECT_TRUE(result.restored_follow_up_task.empty());
    ASSERT_TRUE(data.wf.pending_agent_resumes.contains("worker-3"));
    EXPECT_EQ(data.wf.pending_agent_resumes.at("worker-3").prompt, "status after restore");
    EXPECT_EQ(data.wf.pending_agent_resumes.at("worker-3").tag, "follow-up");
    EXPECT_TRUE(data.wf.pending_agent_resumes.at("worker-3").automatic_retry);
    EXPECT_EQ(data.wf.pending_agent_resumes.at("worker-3").queued_tick, 4321u);
    ASSERT_NE(team_app::findTreeAgent(data.wf.tree_agents, "worker-3"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(data.wf.tree_agents, "worker-3")->status, "done");
}

TEST(SessionRestoreServiceTest, ReplayRestoreSessionsSkipsInertRuntimeSessionStates) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.session_states = {
        json{
            {"id", "fenrus"},
            {"role", "leader"},
            {"output_buffer", "stale reviewer shell"},
        },
        json{
            {"id", "worker-2-session"},
            {"role", "worker"},
            {"current_run_task",
             {
                 {"prompt", "Resume worker 2"},
                 {"tag", "worker-2-task-1"},
             }},
        },
    };

    std::vector<std::string> restored_ids;
    service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 777,
        .restore_runtime_session =
            [&restored_ids](const json& state) {
                restored_ids.push_back(state.value("id", std::string{}));
                return state.value("id", std::string{});
            },
        .resolve_agent_id_for_session =
            [](std::string_view process_id) {
                return process_id == "worker-2-session"
                    ? std::string("worker-2")
                    : std::string(process_id);
            },
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task = parseValidationFollowUpTask,
        .ensure_validation_follow_up_indicator = ensureValidationFollowUpIndicator,
    });

    ASSERT_EQ(restored_ids.size(), 1u);
    EXPECT_EQ(restored_ids.front(), "worker-2-session");
    ASSERT_TRUE(data.wf.pending_agent_resumes.contains("worker-2"));
    EXPECT_EQ(data.wf.pending_agent_resumes.at("worker-2").tag, "worker-2-task-1");
}

TEST(SessionRestoreServiceTest, ReplayRestoreSessionsSkipsRuntimeReplayWhenPendingResumeAlreadyExists) {
    team_app::SessionRestoreService service;
    team_app::SessionRestoreService::RestoreData data;
    data.wf.tree_agents = {
        {"erasmus", L"Erasmus", "leader", "paused", {}},
    };
    data.wf.pending_agent_resumes["erasmus"] = {
        .prompt = "resume archived turn",
        .tag = "manual-followup-erasmus-restored",
        .detail = "You've hit your limit · switch launchers to continue.",
        .automatic_retry = false,
        .queued_tick = 55,
    };
    data.session_states = {
        json{
            {"id", "erasmus-restored-claude"},
            {"role", "leader"},
            {"failed_run",
             {
                 {"prompt", "stale restored process prompt"},
                 {"tag", "manual-followup-erasmus-restored"},
                 {"detail", "You've hit your limit · switch launchers to continue."},
                 {"likely_transient", false},
             }},
        },
    };

    std::vector<std::string> restored_ids;
    service.replayRestoreSessions({
        .data = data,
        .current_tick_ms = 777,
        .restore_runtime_session =
            [&restored_ids](const json& state) {
                restored_ids.push_back(state.value("id", std::string{}));
                return state.value("id", std::string{});
            },
        .resolve_agent_id_for_session =
            [](std::string_view process_id) {
                return process_id == "erasmus-restored-claude"
                    ? std::string("erasmus")
                    : std::string(process_id);
            },
        .is_recoverable_failed_turn = nullptr,
        .parse_validation_follow_up_task = nullptr,
        .ensure_validation_follow_up_indicator = nullptr,
    });

    EXPECT_TRUE(restored_ids.empty());
    ASSERT_TRUE(data.wf.pending_agent_resumes.contains("erasmus"));
    EXPECT_EQ(data.wf.pending_agent_resumes.at("erasmus").prompt, "resume archived turn");
    EXPECT_FALSE(data.wf.pending_agent_resumes.at("erasmus").automatic_retry);
}

TEST(SessionRestoreServiceTest, RepairRestoredRuntimeStateRecoversPlanAndNormalizesZombieSessions) {
    team_app::SessionRestoreService service;
    team_app::TeamWorkflowState wf;
    wf.phase = team_app::Phase::Planning;
    wf.tree_agents = {
        {"erasmus", L"Erasmus", "leader", "paused", {}},
        {"worker-1", L"Worker 1", "worker", "working", {}},
    };
    wf.pending_agent_resumes["erasmus"] = {
        .prompt = "redo plan",
        .tag = "erasmus-plan",
    };

    std::string recovered_plan =
        "Implementation plan:\n"
        "1. Extract the controller.\n"
        "2. Move shared restore logic.\n"
        "3. Add parity tests.\n"
        "4. Verify both shells share the workflow core.\n"
        "5. Keep the platform view thin.\n"
        "6. Re-run the tests.\n";
    while (recovered_plan.size() < 240) {
        recovered_plan += "Additional planning detail for restore recovery.\n";
    }

    MutableHost host;
    team_app::runtime::SessionSnapshot erasmus_snapshot;
    erasmus_snapshot.id = "erasmus-session";
    erasmus_snapshot.role = "leader";
    erasmus_snapshot.label = L"Erasmus";
    erasmus_snapshot.status = team_app::runtime::SessionStatus::Running;
    erasmus_snapshot.output_buffer =
        "[Team App] restore marker\n" + recovered_plan + "[Claude] tool: memory save\n";
    erasmus_snapshot.has_live_process = true;
    host.add(std::move(erasmus_snapshot));

    team_app::runtime::SessionSnapshot zombie_snapshot;
    zombie_snapshot.id = "worker-1-session";
    zombie_snapshot.role = "worker";
    zombie_snapshot.label = L"Worker 1";
    zombie_snapshot.status = team_app::runtime::SessionStatus::Running;
    zombie_snapshot.awaiting_response = false;
    zombie_snapshot.has_finished_run = false;
    zombie_snapshot.completion_handled = false;
    zombie_snapshot.has_live_process = false;
    TestSession& zombie = host.add(std::move(zombie_snapshot));

    const auto result = service.repairRestoredRuntimeState({
        .wf = wf,
        .host = host,
        .resolve_agent_id_for_session =
            [](std::string_view process_id) {
                if (process_id == "erasmus-session") {
                    return std::string("erasmus");
                }
                if (process_id == "worker-1-session") {
                    return std::string("worker-1");
                }
                return std::string(process_id);
            },
        .leader_baseline_status =
            [](const std::string& agent_id) {
                return agent_id == "erasmus" ? std::string("planning") : std::string("working");
            },
    });

    EXPECT_EQ(result.recovered_erasmus_plan, team_app::trimCopy(recovered_plan));
    EXPECT_EQ(result.normalized_stale_sessions, 1);
    EXPECT_EQ(wf.erasmus_plan, team_app::trimCopy(recovered_plan));
    EXPECT_EQ(wf.erasmus_history, team_app::trimCopy(recovered_plan));
    EXPECT_TRUE(wf.plan_review_pending);
    EXPECT_FALSE(wf.pending_agent_resumes.contains("erasmus"));
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "erasmus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->status, "planning");
    EXPECT_EQ(zombie.status(), team_app::runtime::SessionStatus::Done);
    EXPECT_TRUE(zombie.completionHandled());
}

} // namespace
