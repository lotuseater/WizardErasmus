#include "team_app/managed_terminal_registry.h"

#include <gtest/gtest.h>

#include <nlohmann/json.hpp>

#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <optional>
#include <string>

namespace {

using json = nlohmann::json;

class ScopedEnvVar {
public:
    ScopedEnvVar(std::string key, std::optional<std::string> value)
        : key_(std::move(key)) {
        if (const char* existing = std::getenv(key_.c_str())) {
            old_value_ = std::string(existing);
        }
        set(std::move(value));
    }

    ~ScopedEnvVar() { restore(); }

    ScopedEnvVar(const ScopedEnvVar&) = delete;
    ScopedEnvVar& operator=(const ScopedEnvVar&) = delete;

private:
    void set(std::optional<std::string> value) {
#ifdef _WIN32
        _putenv_s(key_.c_str(), value.has_value() ? value->c_str() : "");
#else
        if (value.has_value()) {
            setenv(key_.c_str(), value->c_str(), 1);
        } else {
            unsetenv(key_.c_str());
        }
#endif
    }

    void restore() {
#ifdef _WIN32
        _putenv_s(key_.c_str(), old_value_.has_value() ? old_value_->c_str() : "");
#else
        if (old_value_.has_value()) {
            setenv(key_.c_str(), old_value_->c_str(), 1);
        } else {
            unsetenv(key_.c_str());
        }
#endif
    }

    std::string key_;
    std::optional<std::string> old_value_;
};

class ScopedTempDir {
public:
    explicit ScopedTempDir(std::string stem)
        : path_(std::filesystem::temp_directory_path() /
                (std::move(stem) + "_" +
                 std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()))) {
        std::filesystem::create_directories(path_);
    }

    ~ScopedTempDir() {
        std::error_code ec;
        std::filesystem::remove_all(path_, ec);
    }

    [[nodiscard]] const std::filesystem::path& path() const { return path_; }

private:
    std::filesystem::path path_;
};

void writeJson(const std::filesystem::path& path, const json& payload) {
    std::filesystem::create_directories(path.parent_path());
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    ASSERT_TRUE(out.good()) << "failed to write " << path;
    out << payload.dump(2);
}

} // namespace

TEST(TeamAppManagedTerminalRegistryTest, JoinsRuntimeSessionsWithManagedSidecarsByPid) {
    ScopedTempDir sandbox("wizard_team_app_managed_terminals");
    const ScopedEnvVar sidecar_dir("WIZARD_MANAGED_TERMINAL_SIDECAR_DIR", sandbox.path().string());

    writeJson(sandbox.path() / "codex-4242.json",
              json{
                  {"session_id", "codex-4242"},
                  {"provider", "codex"},
                  {"command_name", "resume"},
                  {"window_title", "Codex Loop 4242"},
                  {"transport", "managed_console"},
                  {"state", "running"},
                  {"semantic_adapter", "codex"},
                  {"semantic_state", "plan_mode"},
                  {"cwd", "C:/repo"},
                  {"process_pid", 4242},
                  {"loop_target_pwsh_pid", 4242},
                  {"loop_target_pwsh_pipe", "wizard-loop-target-4242"},
                  {"loop_driver_pwsh_pipe", "wizard-loop-driver-4242"},
                  {"spawn_via", "start_wizard_managed_terminal"},
                  {"terminal_display_host", "windows_terminal"},
                  {"pwsh_exe", "C:/Wizard/pwsh.exe"},
                  {"wt_exe", "C:/Tools/wt.exe"},
                  {"wt_window_target", "wizard-loops"},
                  {"wt_tab_title", "Codex Loop 4242"},
                  {"wt_tab_color", "#2563EB"},
                  {"powershell_analysis_cache_path", "C:/Cache/codex-4242.cache"},
                  {"powershell_analysis_cache_source", "default"},
                  {"analysis_cache_isolated", true},
                  {"last_text_source", "uia"},
                  {"last_delivery_mode", "background_success"},
              });
    writeJson(sandbox.path() / "claude-9999.json",
              json{
                  {"session_id", "claude-9999"},
                  {"provider", "claude"},
                  {"process_pid", 9999},
              });

    team_app::runtime::SessionSnapshot session;
    session.id = "worker-1";
    session.role = "worker";
    session.transport = team_app::runtime::SessionTransport::ExecSingleTurn;
    session.status = team_app::runtime::SessionStatus::Running;
    session.process_pid = 4242;
    session.exit_code = 0;
    session.has_live_process = true;
    session.working_directory = "C:/repo";
    session.session_thread_id = "thread-1";
    session.stream_json_session_id = "stream-1";

    const json managed = team_app::buildManagedTerminalSnapshot({session});
    ASSERT_TRUE(managed.is_array());
    ASSERT_EQ(managed.size(), 1u);
    const json& entry = managed[0];
    EXPECT_EQ(entry.value("agent_id", std::string{}), "worker-1");
    EXPECT_EQ(entry.value("runtime_process_pid", 0u), 4242u);
    EXPECT_EQ(entry.value("runtime_transport", std::string{}), "exec_single_turn");
    EXPECT_EQ(entry.value("runtime_status", std::string{}), "running");
    EXPECT_EQ(entry.value("managed_session_id", std::string{}), "codex-4242");
    EXPECT_EQ(entry.value("provider", std::string{}), "codex");
    EXPECT_EQ(entry.value("semantic_state", std::string{}), "plan_mode");
    EXPECT_EQ(entry.value("last_text_source", std::string{}), "uia");
    EXPECT_EQ(entry.value("pwsh_pipe", std::string{}), "wizard-loop-target-4242");
    EXPECT_EQ(entry.value("driver_pwsh_pipe", std::string{}), "wizard-loop-driver-4242");
    EXPECT_EQ(entry.value("loop_target_pwsh_pid", 0u), 4242u);
    EXPECT_EQ(entry.value("spawn_via", std::string{}), "start_wizard_managed_terminal");
    EXPECT_EQ(entry.value("terminal_display_host", std::string{}), "windows_terminal");
    EXPECT_EQ(entry.value("pwsh_exe", std::string{}), "C:/Wizard/pwsh.exe");
    EXPECT_EQ(entry.value("wt_exe", std::string{}), "C:/Tools/wt.exe");
    EXPECT_EQ(entry.value("wt_window_target", std::string{}), "wizard-loops");
    EXPECT_EQ(entry.value("wt_tab_title", std::string{}), "Codex Loop 4242");
    EXPECT_EQ(entry.value("wt_tab_color", std::string{}), "#2563EB");
    EXPECT_EQ(entry.value("powershell_analysis_cache_path", std::string{}),
              "C:/Cache/codex-4242.cache");
    EXPECT_EQ(entry.value("powershell_analysis_cache_source", std::string{}), "default");
    EXPECT_TRUE(entry.value("analysis_cache_isolated", false));
    EXPECT_TRUE(entry.value("terminal_live", false));
    EXPECT_TRUE(entry.value("terminal_writable", false));
    EXPECT_EQ(entry.value("terminal_control_mode", std::string{}), "wizard_pwsh_pipe");
    EXPECT_EQ(entry.value("terminal_view_mode", std::string{}), "live_terminal");
}

TEST(TeamAppManagedTerminalRegistryTest, KeepsRuntimeOnlyEntriesWithoutMatchingSidecar) {
    ScopedTempDir sandbox("wizard_team_app_managed_terminals_unmatched");
    const ScopedEnvVar sidecar_dir("WIZARD_MANAGED_TERMINAL_SIDECAR_DIR", sandbox.path().string());

    writeJson(sandbox.path() / "codex-1111.json",
              json{
                  {"session_id", "codex-1111"},
                  {"provider", "codex"},
                  {"process_pid", 1111},
              });

    team_app::runtime::SessionSnapshot no_pid;
    no_pid.id = "worker-1";
    no_pid.process_pid = 0;
    no_pid.launch_profile.preset = team_app::runtime::LaunchPreset::Codex;

    team_app::runtime::SessionSnapshot unmatched;
    unmatched.id = "worker-2";
    unmatched.process_pid = 2222;
    unmatched.has_live_process = true;
    unmatched.status = team_app::runtime::SessionStatus::Running;
    unmatched.transport = team_app::runtime::SessionTransport::InteractiveTerminal;
    unmatched.launch_profile.preset = team_app::runtime::LaunchPreset::ClaudeCode;

    const json managed = team_app::buildManagedTerminalSnapshot({no_pid, unmatched});
    ASSERT_TRUE(managed.is_array());
    ASSERT_EQ(managed.size(), 2u);

    EXPECT_EQ(managed[0].value("agent_id", std::string{}), "worker-1");
    EXPECT_EQ(managed[0].value("provider", std::string{}), "codex");
    EXPECT_EQ(managed[0].value("matched_by", std::string{}), "runtime_only");
    EXPECT_EQ(managed[0].value("state", std::string{}), "runtime_only");
    EXPECT_FALSE(managed[0].value("terminal_live", true));
    EXPECT_FALSE(managed[0].value("terminal_writable", true));
    EXPECT_EQ(managed[0].value("terminal_control_mode", std::string{}), "none");
    EXPECT_EQ(managed[0].value("terminal_view_mode", std::string{}), "transcript_only");

    EXPECT_EQ(managed[1].value("agent_id", std::string{}), "worker-2");
    EXPECT_EQ(managed[1].value("provider", std::string{}), "claude");
    EXPECT_EQ(managed[1].value("matched_by", std::string{}), "runtime_process_only");
    EXPECT_EQ(managed[1].value("state", std::string{}), "runtime_only");
    EXPECT_TRUE(managed[1].value("terminal_live", false));
    EXPECT_TRUE(managed[1].value("terminal_writable", false));
    EXPECT_EQ(managed[1].value("terminal_control_mode", std::string{}), "stdin");
    EXPECT_EQ(managed[1].value("terminal_view_mode", std::string{}), "live_terminal");
}

TEST(TeamAppManagedTerminalRegistryTest, ResolvesAgentIdsFromRuntimeSessionIdsWhenProvided) {
    ScopedTempDir sandbox("wizard_team_app_managed_terminals_resolved");
    const ScopedEnvVar sidecar_dir("WIZARD_MANAGED_TERMINAL_SIDECAR_DIR", sandbox.path().string());

    writeJson(sandbox.path() / "codex-3333.json",
              json{
                  {"session_id", "codex-3333"},
                  {"provider", "codex"},
                  {"process_pid", 3333},
              });

    team_app::runtime::SessionSnapshot session;
    session.id = "worker-3 exec run 12";
    session.process_pid = 3333;
    session.has_live_process = true;
    session.status = team_app::runtime::SessionStatus::Running;
    session.transport = team_app::runtime::SessionTransport::ExecSingleTurn;
    session.launch_profile.preset = team_app::runtime::LaunchPreset::Codex;

    const json managed = team_app::buildManagedTerminalSnapshot(
        {session},
        [](std::string_view session_id) {
            if (session_id == "worker-3 exec run 12") {
                return std::string("worker-3");
            }
            return std::string{};
        });
    ASSERT_TRUE(managed.is_array());
    ASSERT_EQ(managed.size(), 1u);
    EXPECT_EQ(managed[0].value("agent_id", std::string{}), "worker-3");
    EXPECT_TRUE(managed[0].value("terminal_live", false));
    EXPECT_EQ(managed[0].value("terminal_control_mode", std::string{}), "queued_turn");
}
