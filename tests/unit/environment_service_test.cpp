#include <gtest/gtest.h>

#include "team_app/environment_service.h"

#include <nlohmann/json.hpp>

#include <algorithm>
#include <array>
#include <chrono>
#include <condition_variable>
#include <cstdlib>
#include <deque>
#include <filesystem>
#include <fstream>
#include <functional>
#include <mutex>
#include <optional>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

namespace {

using json = nlohmann::json;

class ScopedEnvVar {
public:
    ScopedEnvVar(const char* key, std::string value)
        : key_(key) {
        if (const char* existing = std::getenv(key)) {
            old_value_ = std::string(existing);
        }
        set(std::move(value));
    }

    ~ScopedEnvVar() { restore(); }

private:
    void set(std::string value) {
#ifdef _WIN32
        _putenv_s(key_.c_str(), value.c_str());
#else
        setenv(key_.c_str(), value.c_str(), 1);
#endif
    }

    void restore() {
        if (old_value_.has_value()) {
#ifdef _WIN32
            _putenv_s(key_.c_str(), old_value_->c_str());
#else
            setenv(key_.c_str(), old_value_->c_str(), 1);
#endif
            return;
        }
#ifdef _WIN32
        _putenv_s(key_.c_str(), "");
#else
        unsetenv(key_.c_str());
#endif
    }

    std::string key_;
    std::optional<std::string> old_value_;
};

class ScopedTempHome {
public:
    ScopedTempHome()
        : path_(std::filesystem::temp_directory_path() /
                ("wizard_env_service_test_" +
                 std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()))),
          home_("HOME", path_.string()),
          userprofile_("USERPROFILE", path_.string()),
          localappdata_("LOCALAPPDATA", (path_ / "localappdata").string()),
          run_artifact_root_("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT",
                             (path_ / "localappdata" / "wizard_team_app" / "runs").string()) {
        std::filesystem::create_directories(path_);
    }

    ~ScopedTempHome() {
        std::error_code ec;
        std::filesystem::remove_all(path_, ec);
    }

    [[nodiscard]] const std::filesystem::path& path() const { return path_; }

private:
    std::filesystem::path path_;
    ScopedEnvVar home_;
    ScopedEnvVar userprofile_;
    ScopedEnvVar localappdata_;
    ScopedEnvVar run_artifact_root_;
};

class TestEnvironmentDelegate final : public team_app::EnvironmentService::Delegate {
public:
    struct CommandCall {
        std::vector<std::string> args;
        std::string cwd;
    };

    [[nodiscard]] CommandResult runCommand(const std::vector<std::string>& args,
                                           const std::string& cwd,
                                           int) override {
        calls.push_back({args, cwd});
        if (on_command) {
            on_command(calls.back());
        }
        if (!responses.empty()) {
            CommandResult next = responses.front();
            responses.pop_front();
            return next;
        }
        return {};
    }

    [[nodiscard]] bool confirmProjectTrust(const std::wstring&,
                                           const std::wstring&) override {
        {
            std::lock_guard<std::mutex> lock(confirm_mutex);
            confirm_called = true;
            ++confirm_call_count;
            if (block_confirm_until_notified) {
                confirm_entered = true;
            }
        }
        confirm_cv.notify_all();
        if (block_confirm_until_notified) {
            std::unique_lock<std::mutex> lock(confirm_mutex);
            confirm_cv.wait(lock, [&] { return allow_confirm_return; });
        }
        return confirm_result;
    }

    [[nodiscard]] std::wstring toWideText(const std::string& text) const override {
        return std::wstring(text.begin(), text.end());
    }

    bool confirm_called = false;
    int confirm_call_count = 0;
    bool confirm_result = true;
    bool block_confirm_until_notified = false;
    bool confirm_entered = false;
    bool allow_confirm_return = false;
    std::mutex confirm_mutex;
    std::condition_variable confirm_cv;
    std::function<void(const CommandCall&)> on_command;
    std::deque<CommandResult> responses;
    std::vector<CommandCall> calls;
};

std::filesystem::path configPathFor(const std::filesystem::path& home) {
    return home / ".codex" / "config.toml";
}

void writeText(const std::filesystem::path& path, const std::string& text) {
    std::filesystem::create_directories(path.parent_path());
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    ASSERT_TRUE(out.good());
    out << text;
}

void writeMinimalPeExecutable(const std::filesystem::path& path) {
    std::filesystem::create_directories(path.parent_path());
    std::array<unsigned char, 128> bytes{};
    bytes[0] = 'M';
    bytes[1] = 'Z';
    bytes[0x3C] = 0x40;
    bytes[0x40] = 'P';
    bytes[0x41] = 'E';
    bytes[0x42] = 0x00;
    bytes[0x43] = 0x00;
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    ASSERT_TRUE(out.good());
    out.write(reinterpret_cast<const char*>(bytes.data()),
              static_cast<std::streamsize>(bytes.size()));
}

std::string readText(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    return std::string((std::istreambuf_iterator<char>(in)),
                       std::istreambuf_iterator<char>());
}

std::string yamlEncodedPath(const std::filesystem::path& path) {
    return json(path.string()).dump();
}

int countProjectHeaders(const std::string& content, const std::string& project_path) {
    int count = 0;
    std::istringstream stream(content);
    std::string line;
    while (std::getline(stream, line)) {
        if (line.find("[projects.") != std::string::npos &&
            line.find(project_path) != std::string::npos) {
            ++count;
        }
    }
    return count;
}

class ScopedCurrentPath {
public:
    explicit ScopedCurrentPath(std::filesystem::path path)
        : old_(std::filesystem::current_path()) {
        std::filesystem::current_path(std::move(path));
    }

    ~ScopedCurrentPath() {
        std::error_code ec;
        std::filesystem::current_path(old_, ec);
    }

private:
    std::filesystem::path old_;
};

std::vector<std::string> splitCsv(const std::string& raw) {
    std::vector<std::string> values;
    std::stringstream stream(raw);
    std::string item;
    while (std::getline(stream, item, ',')) {
        if (!item.empty()) {
            values.push_back(item);
        }
    }
    return values;
}

std::string defaultSafeFilteredToolsCsv() {
    return "kb_status,search_symbols,smart_context,recall_lessons,get_project_notes,"
           "recall_procedure,cognitive_pulse,prepare_context,error_diagnosis,tool_usage_stats,"
           "project_detect,codex_history_report,memory_hygiene_report,cache_hotspots,cache_stats,"
           "first_moves_predict,first_moves_logic_advice,first_moves_stats";
}

std::string promotionCandidateSafeFilteredToolsCsv() {
    return defaultSafeFilteredToolsCsv();
}

void writeWizardRepoSkeleton(const std::filesystem::path& root,
                             const std::string& safe_filtered_tools_csv = defaultSafeFilteredToolsCsv()) {
    writeText(root / "src" / "mcp" / "codex_bridge_server.py", "# bridge\n");
    writeText(root / "src" / "team_app" / "project_scanner.py", "# scanner\n");
    writeText(root / "src" / "automation" / "python" / "dab.py", "# dab\n");
    writeText(root / "build-host" / "wizard_erasmus", "");
#ifdef _WIN32
    writeMinimalPeExecutable(root / "build" / "wizard_erasmus.exe");
#endif
    json ladder{
        {"safe_filtered_default_tools", splitCsv(safe_filtered_tools_csv)},
        {"safe_filtered_promotion_candidate_tools", splitCsv(promotionCandidateSafeFilteredToolsCsv())},
        {"steps", json::array()},
        {"base_canaries", json::array()},
    };
    writeText(root / "config" / "tool_rollout" / "ladder.json", ladder.dump(2) + "\n");
}

bool commandHasArg(const std::vector<std::string>& args, const std::string& value) {
    return std::find(args.begin(), args.end(), value) != args.end();
}

TEST(EnvironmentServiceTest, TreatsDoubleQuotedTrustedProjectAsAlreadyTrusted) {
    ScopedTempHome temp_home;
    const std::filesystem::path project = temp_home.path() / "repo";
    std::filesystem::create_directories(project);
    const std::filesystem::path config_path = configPathFor(temp_home.path());
    const std::string normalized = std::filesystem::absolute(project).generic_string();
    writeText(config_path,
              "model = \"gpt-5.5\"\n\n"
              "[projects.\"" + normalized + "\"]\n"
              "trust_level = \"trusted\"\n");

    TestEnvironmentDelegate delegate;
    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    std::optional<bool> automation_decision = true;

    const auto outcome = service.ensureProjectTrust(
        wf,
        project.string(),
        "Codex",
        true,
        automation_decision,
        project.string());

    EXPECT_TRUE(outcome.ok);
    EXPECT_EQ(wf.trust_status, "trusted");
    EXPECT_FALSE(delegate.confirm_called);
    const std::string content = readText(config_path);
    EXPECT_EQ(countProjectHeaders(content, normalized), 1);
}

TEST(EnvironmentServiceTest, TreatsSingleQuotedTrustLevelAsAlreadyTrusted) {
    ScopedTempHome temp_home;
    const std::filesystem::path project = temp_home.path() / "repo";
    std::filesystem::create_directories(project);
    const std::filesystem::path config_path = configPathFor(temp_home.path());
    const std::string normalized = std::filesystem::absolute(project).generic_string();
    writeText(config_path,
              "model = \"gpt-5.5\"\n\n"
              "[projects.\"" + normalized + "\"]\n"
              "trust_level = 'trusted'\n");

    TestEnvironmentDelegate delegate;
    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    std::optional<bool> automation_decision = true;

    const auto outcome = service.ensureProjectTrust(
        wf,
        project.string(),
        "Codex",
        true,
        automation_decision,
        project.string());

    EXPECT_TRUE(outcome.ok);
    EXPECT_EQ(wf.trust_status, "trusted");
    EXPECT_FALSE(delegate.confirm_called);
    const std::string content = readText(config_path);
    EXPECT_EQ(countProjectHeaders(content, normalized), 1);
}

TEST(EnvironmentServiceTest, DeduplicatesMixedQuoteProjectSectionsWhenWritingTrust) {
    ScopedTempHome temp_home;
    const std::filesystem::path project = temp_home.path() / "repo";
    std::filesystem::create_directories(project);
    const std::filesystem::path config_path = configPathFor(temp_home.path());
    const std::string normalized = std::filesystem::absolute(project).generic_string();
    writeText(config_path,
              "model = \"gpt-5.5\"\n\n"
              "[projects.\"" + normalized + "\"]\n"
              "sandbox_mode = \"workspace-write\"\n\n"
              "[projects.'" + normalized + "']\n"
              "approval_policy = \"never\"\n");

    TestEnvironmentDelegate delegate;
    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    std::optional<bool> automation_decision = true;

    const auto outcome = service.ensureProjectTrust(
        wf,
        project.string(),
        "Codex",
        true,
        automation_decision,
        project.string());

    EXPECT_TRUE(outcome.ok);
    EXPECT_EQ(wf.trust_status, "trusted");

    const std::string content = readText(config_path);
    EXPECT_EQ(countProjectHeaders(content, normalized), 1);
    EXPECT_NE(content.find("sandbox_mode = \"workspace-write\""), std::string::npos);
    EXPECT_NE(content.find("trust_level = \"trusted\""), std::string::npos);
}

TEST(EnvironmentServiceTest, TreatsWindowsLongPathTrustedProjectAsAlreadyTrusted) {
    ScopedTempHome temp_home;
    const std::filesystem::path project = temp_home.path() / "repo";
    std::filesystem::create_directories(project);
    const std::filesystem::path config_path = configPathFor(temp_home.path());
    const std::string normalized = std::filesystem::absolute(project).generic_string();
    writeText(config_path,
              "model = \"gpt-5.5\"\n\n"
              "[projects.'\\\\?\\" + normalized + "']\n"
              "trust_level = \"trusted\"\n");

    TestEnvironmentDelegate delegate;
    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    std::optional<bool> automation_decision = true;

    const auto outcome = service.ensureProjectTrust(
        wf,
        project.string(),
        "Codex",
        true,
        automation_decision,
        project.string());

    EXPECT_TRUE(outcome.ok);
    EXPECT_EQ(wf.trust_status, "trusted");
    EXPECT_FALSE(delegate.confirm_called);
    const std::string content = readText(config_path);
    EXPECT_EQ(countProjectHeaders(content, normalized), 1);
}

TEST(EnvironmentServiceTest, SerializesConcurrentTrustApprovalForSameProject) {
    ScopedTempHome temp_home;
    const std::filesystem::path project = temp_home.path() / "repo";
    std::filesystem::create_directories(project);

    TestEnvironmentDelegate delegate;
    delegate.block_confirm_until_notified = true;
    team_app::EnvironmentService service(delegate);

    team_app::TeamWorkflowState wf1;
    team_app::TeamWorkflowState wf2;
    std::optional<bool> automation_decision_1;
    std::optional<bool> automation_decision_2;
    team_app::EnvironmentService::TrustOutcome outcome1;
    team_app::EnvironmentService::TrustOutcome outcome2;

    std::thread first([&] {
        outcome1 = service.ensureProjectTrust(
            wf1,
            project.string(),
            "Codex",
            false,
            automation_decision_1,
            project.string());
    });

    {
        std::unique_lock<std::mutex> lock(delegate.confirm_mutex);
        delegate.confirm_cv.wait(lock, [&] { return delegate.confirm_entered; });
    }

    std::thread second([&] {
        outcome2 = service.ensureProjectTrust(
            wf2,
            project.string(),
            "Codex",
            false,
            automation_decision_2,
            project.string());
    });

    {
        std::lock_guard<std::mutex> lock(delegate.confirm_mutex);
        delegate.allow_confirm_return = true;
    }
    delegate.confirm_cv.notify_all();

    first.join();
    second.join();

    EXPECT_TRUE(outcome1.ok);
    EXPECT_TRUE(outcome2.ok);
    EXPECT_EQ(delegate.confirm_call_count, 1);
    EXPECT_EQ(wf1.trust_status, "trusted");
    EXPECT_EQ(wf2.trust_status, "trusted");
}

TEST(EnvironmentServiceTest, WrittenWindowsStyleTrustedProjectIsRecognizedOnNextCheck) {
    ScopedTempHome temp_home;
    const std::filesystem::path project = temp_home.path() / "repo";
    std::filesystem::create_directories(project);

    TestEnvironmentDelegate delegate;
    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf_write;
    std::optional<bool> automation_decision = true;

    const auto first = service.ensureProjectTrust(
        wf_write,
        project.string(),
        "Codex",
        true,
        automation_decision,
        project.string());

    ASSERT_TRUE(first.ok);
    ASSERT_EQ(wf_write.trust_status, "trusted");

    const std::filesystem::path config_path = configPathFor(temp_home.path());
    const std::string config_text = readText(config_path);
#ifdef _WIN32
    EXPECT_NE(config_text.find("[projects.'\\\\?\\"), std::string::npos);
#endif

    delegate.confirm_called = false;
    team_app::TeamWorkflowState wf_read;
    std::optional<bool> second_decision;
    const auto second = service.ensureProjectTrust(
        wf_read,
        project.string(),
        "Codex",
        false,
        second_decision,
        project.string());

    EXPECT_TRUE(second.ok);
    EXPECT_EQ(wf_read.trust_status, "trusted");
    EXPECT_FALSE(delegate.confirm_called);
}

TEST(EnvironmentServiceTest, ReconcileProjectTrustStateClearsStaleRestorePromptWhenTrusted) {
    ScopedTempHome temp_home;
    const std::filesystem::path project = temp_home.path() / "repo";
    std::filesystem::create_directories(project);
    const std::filesystem::path config_path = configPathFor(temp_home.path());
    const std::string normalized = std::filesystem::absolute(project).generic_string();
    writeText(config_path,
              "model = \"gpt-5.5\"\n\n"
              "[projects.\"" + normalized + "\"]\n"
              "trust_level = \"trusted\"\n");

    TestEnvironmentDelegate delegate;
    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    wf.target_project_path = project.string();
    wf.trust_status = "prompt_required";
    wf.pending_trust_project = project.string();

    service.reconcileProjectTrustState(wf);

    EXPECT_EQ(wf.trust_status, "trusted");
    EXPECT_TRUE(wf.pending_trust_project.empty());
    EXPECT_FALSE(delegate.confirm_called);
}

TEST(EnvironmentServiceTest, ReconcileProjectTrustStateLeavesUntrustedRestorePromptAlone) {
    ScopedTempHome temp_home;
    const std::filesystem::path project = temp_home.path() / "repo";
    std::filesystem::create_directories(project);

    TestEnvironmentDelegate delegate;
    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    wf.target_project_path = project.string();
    wf.trust_status = "prompt_required";
    wf.pending_trust_project = project.string();

    service.reconcileProjectTrustState(wf);

    EXPECT_EQ(wf.trust_status, "prompt_required");
    EXPECT_EQ(wf.pending_trust_project, project.string());
    EXPECT_FALSE(delegate.confirm_called);
}

TEST(EnvironmentServiceTest, CodexMcpRewriteDoesNotDropConcurrentTrustWrite) {
    ScopedTempHome temp_home;
    const std::filesystem::path repo_root = temp_home.path() / "wizard_repo";
    const std::filesystem::path project_mcp = temp_home.path() / "project_mcp";
    const std::filesystem::path project_trust = temp_home.path() / "project_trust";
    std::filesystem::create_directories(project_mcp);
    std::filesystem::create_directories(project_trust);
    writeWizardRepoSkeleton(repo_root);
    ScopedCurrentPath scoped_cwd(repo_root);
    ScopedEnvVar codex_cli("WIZARD_CODEX_CLI", "/usr/bin/codex");

    const std::filesystem::path config_path = configPathFor(temp_home.path());
    writeText(config_path,
              "[projects.'\\\\?\\C:\\\\Users\\\\Oleh\\\\Documents\\\\GitHub\\\\DonutGame']\n"
              "trust_level = \"trusted\"\n");

    TestEnvironmentDelegate delegate;
    std::mutex barrier_mutex;
    std::condition_variable barrier_cv;
    bool get_started = false;
    bool allow_get_return = false;
    bool trust_write_finished = false;

    delegate.on_command =
        [&](const TestEnvironmentDelegate::CommandCall& call) {
            if (call.args.size() >= 3 && call.args[1] == "mcp" && call.args[2] == "get") {
                {
                    std::lock_guard<std::mutex> lock(barrier_mutex);
                    get_started = true;
                }
                barrier_cv.notify_all();
                std::unique_lock<std::mutex> lock(barrier_mutex);
                barrier_cv.wait(lock, [&] { return allow_get_return; });
                return;
            }
            if (call.args.size() >= 3 && call.args[1] == "mcp" && call.args[2] == "add") {
                writeText(config_path,
                          "[mcp_servers.wizard-codex]\n"
                          "command = \"python\"\n"
                          "args = ['bridge.py']\n");
            }
        };
    delegate.responses.push_back(CommandResult{.success = false, .stderr_output = "missing", .exit_code = 1});
    delegate.responses.push_back(CommandResult{.success = true, .stdout_output = "{\"ok\":true}", .exit_code = 0});

    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf_mcp;
    team_app::TeamWorkflowState wf_trust;
    LaunchProfile profile;
    profile.preset = LaunchPreset::Codex;
    profile.wizard_bridge_mode = WizardBridgeMode::SafeFiltered;

    std::thread mcp_thread([&] {
        ASSERT_TRUE(service.ensureCodexMcpServer(wf_mcp, profile, project_mcp.string()));
    });

    {
        std::unique_lock<std::mutex> lock(barrier_mutex);
        barrier_cv.wait(lock, [&] { return get_started; });
    }

    std::thread trust_thread([&] {
        std::optional<bool> automation_decision = true;
        const auto outcome = service.ensureProjectTrust(
            wf_trust,
            project_trust.string(),
            "Codex",
            true,
            automation_decision,
            project_trust.string());
        EXPECT_TRUE(outcome.ok);
        std::lock_guard<std::mutex> lock(barrier_mutex);
        trust_write_finished = true;
    });

    {
        std::unique_lock<std::mutex> lock(barrier_mutex);
        barrier_cv.wait_for(lock, std::chrono::milliseconds(200), [&] { return trust_write_finished; });
        allow_get_return = true;
    }
    barrier_cv.notify_all();

    mcp_thread.join();
    trust_thread.join();

    const std::string config_text = readText(config_path);
    EXPECT_NE(config_text.find(project_trust.string()), std::string::npos);
    EXPECT_NE(config_text.find("trust_level = \"trusted\""), std::string::npos);
    EXPECT_EQ(wf_trust.trust_status, "trusted");
}

TEST(EnvironmentServiceTest, LocalTrustedRegistryRewritesMissingCodexTrustWithoutPrompt) {
    ScopedTempHome temp_home;
    const std::filesystem::path project = temp_home.path() / "repo";
    std::filesystem::create_directories(project);

    TestEnvironmentDelegate delegate;
    team_app::EnvironmentService service(delegate);

    team_app::TeamWorkflowState wf_write;
    std::optional<bool> automation_decision = true;
    const auto first = service.ensureProjectTrust(
        wf_write,
        project.string(),
        "Codex",
        true,
        automation_decision,
        project.string());
    ASSERT_TRUE(first.ok);
    ASSERT_EQ(wf_write.trust_status, "trusted");

    const std::filesystem::path config_path = configPathFor(temp_home.path());
    writeText(config_path, "model = \"gpt-5.5\"\n");

    delegate.confirm_called = false;
    team_app::TeamWorkflowState wf_read;
    std::optional<bool> second_decision;
    const auto second = service.ensureProjectTrust(
        wf_read,
        project.string(),
        "Codex",
        false,
        second_decision,
        project.string());

    EXPECT_TRUE(second.ok);
    EXPECT_EQ(wf_read.trust_status, "trusted");
    EXPECT_FALSE(delegate.confirm_called);

    const std::string config_text = readText(config_path);
    EXPECT_NE(config_text.find("trust_level = \"trusted\""), std::string::npos);
    EXPECT_NE(config_text.find(project.filename().string()), std::string::npos);
}

TEST(EnvironmentServiceTest, ReconcileProjectTrustStateUsesLocalRegistryToClearRestorePrompt) {
    ScopedTempHome temp_home;
    const std::filesystem::path project = temp_home.path() / "repo";
    std::filesystem::create_directories(project);

    TestEnvironmentDelegate delegate;
    team_app::EnvironmentService service(delegate);

    team_app::TeamWorkflowState wf_write;
    std::optional<bool> automation_decision = true;
    const auto first = service.ensureProjectTrust(
        wf_write,
        project.string(),
        "Codex",
        true,
        automation_decision,
        project.string());
    ASSERT_TRUE(first.ok);

    const std::filesystem::path config_path = configPathFor(temp_home.path());
    writeText(config_path, "model = \"gpt-5.5\"\n");

    team_app::TeamWorkflowState wf_restore;
    wf_restore.target_project_path = project.string();
    wf_restore.pending_trust_project = project.string();
    wf_restore.trust_status = "prompt_required";

    service.reconcileProjectTrustState(wf_restore);

    EXPECT_EQ(wf_restore.trust_status, "trusted");
    EXPECT_TRUE(wf_restore.pending_trust_project.empty());
    EXPECT_NE(readText(config_path).find("trust_level = \"trusted\""), std::string::npos);
}

TEST(EnvironmentServiceTest, InstallsSafeFilteredCodexBridgeWithRolloutConfig) {
    ScopedTempHome temp_home;
    const std::filesystem::path repo_root = temp_home.path() / "wizard_repo";
    const std::filesystem::path project = temp_home.path() / "project";
    std::filesystem::create_directories(project);
    writeWizardRepoSkeleton(repo_root);
    ScopedCurrentPath scoped_cwd(repo_root);
    ScopedEnvVar codex_cli("WIZARD_CODEX_CLI", "/usr/bin/codex");

    TestEnvironmentDelegate delegate;
    delegate.responses.push_back(CommandResult{});
    delegate.responses.push_back(CommandResult{.success = true, .stdout_output = "{\"ok\":true}", .exit_code = 0});

    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    LaunchProfile profile;
    profile.preset = LaunchPreset::Codex;
    profile.wizard_bridge_mode = WizardBridgeMode::SafeFiltered;

    ASSERT_TRUE(service.ensureCodexMcpServer(wf, profile, project.string()));
    ASSERT_EQ(delegate.calls.size(), 2u);

    const auto& add_call = delegate.calls[1].args;
    EXPECT_TRUE(commandHasArg(add_call, "wizard-codex"));
    EXPECT_TRUE(commandHasArg(add_call, "--env"));
    EXPECT_TRUE(commandHasArg(add_call,
                              "WIZARD_CODEX_ALLOWED_TOOLS=" + defaultSafeFilteredToolsCsv()));

    const std::filesystem::path rollout_config = temp_home.path() / ".codex" / "wizard-team-app-rollout.yaml";
    EXPECT_TRUE(commandHasArg(add_call, "WIZARD_CODEX_CONFIG=" + rollout_config.string()));
    const std::string config_text = readText(rollout_config);
    const auto canonical_repo_root = std::filesystem::weakly_canonical(repo_root);
    const auto canonical_project = std::filesystem::weakly_canonical(project);
    EXPECT_NE(config_text.find(yamlEncodedPath(canonical_repo_root)), std::string::npos);
    EXPECT_NE(config_text.find(yamlEncodedPath(canonical_project)), std::string::npos);
}

TEST(EnvironmentServiceTest, CodexMcpInstallRestoresUnrelatedConfigSectionsAfterCliRewrite) {
    ScopedTempHome temp_home;
    const std::filesystem::path repo_root = temp_home.path() / "wizard_repo";
    const std::filesystem::path project = temp_home.path() / "project";
    std::filesystem::create_directories(project);
    writeWizardRepoSkeleton(repo_root);
    ScopedCurrentPath scoped_cwd(repo_root);
    ScopedEnvVar codex_cli("WIZARD_CODEX_CLI", "/usr/bin/codex");

    const std::filesystem::path config_path = configPathFor(temp_home.path());
    writeText(config_path,
              "[projects.'\\\\?\\C:\\\\Users\\\\Oleh\\\\Documents\\\\GitHub\\\\AutoEarn']\n"
              "trust_level = \"trusted\"\n\n"
              "[projects.'\\\\?\\C:\\\\Users\\\\Oleh\\\\Documents\\\\GitHub\\\\Wizard_Erasmus']\n"
              "trust_level = \"trusted\"\n\n"
              "[windows]\n"
              "sandbox = \"elevated\"\n");

    TestEnvironmentDelegate delegate;
    delegate.on_command = [&config_path](const TestEnvironmentDelegate::CommandCall& call) {
        if (std::find(call.args.begin(), call.args.end(), "add") != call.args.end() &&
            std::find(call.args.begin(), call.args.end(), "wizard-codex") != call.args.end()) {
            writeText(config_path,
                      "[mcp_servers.wizard-codex]\n"
                      "command = \"python\"\n"
                      "args = ['bridge.py']\n\n"
                      "[mcp_servers.wizard-codex.env]\n"
                      "WIZARD_CODEX_BINARY = 'wizard_erasmus.exe'\n");
        }
    };
    delegate.responses.push_back(CommandResult{});
    delegate.responses.push_back(CommandResult{.success = true, .stdout_output = "{\"ok\":true}", .exit_code = 0});

    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    LaunchProfile profile;
    profile.preset = LaunchPreset::Codex;
    profile.wizard_bridge_mode = WizardBridgeMode::SafeFiltered;

    ASSERT_TRUE(service.ensureCodexMcpServer(wf, profile, project.string()));

    const std::string config_text = readText(config_path);
    EXPECT_NE(config_text.find("GitHub\\\\AutoEarn"), std::string::npos);
    EXPECT_NE(config_text.find("GitHub\\\\Wizard_Erasmus"), std::string::npos);
    EXPECT_NE(config_text.find("[windows]"), std::string::npos);
    EXPECT_NE(config_text.find("sandbox = \"elevated\""), std::string::npos);
    EXPECT_NE(config_text.find("[mcp_servers.wizard-codex]"), std::string::npos);
}

TEST(EnvironmentServiceTest, RepairsInvalidBridgeBinaryBeforeInstallingCodexBridge) {
    ScopedTempHome temp_home;
    const std::filesystem::path repo_root = temp_home.path() / "wizard_repo";
    const std::filesystem::path project = temp_home.path() / "project";
    std::filesystem::create_directories(project);
    writeWizardRepoSkeleton(repo_root);
    std::filesystem::remove(repo_root / "build-host" / "wizard_erasmus");
#ifdef _WIN32
    std::filesystem::remove(repo_root / "build" / "wizard_erasmus.exe");
#endif
    ScopedCurrentPath scoped_cwd(repo_root);
    ScopedEnvVar codex_cli("WIZARD_CODEX_CLI", "/usr/bin/codex");

    TestEnvironmentDelegate delegate;
    delegate.on_command = [&repo_root](const TestEnvironmentDelegate::CommandCall& call) {
        if (call.args.size() >= 4 &&
            call.args[0] == "cmake" &&
            call.args[1] == "--build" &&
            call.args[2] == "build" &&
            call.args[3] == "--target") {
#ifdef _WIN32
            writeMinimalPeExecutable(repo_root / "build" / "wizard_erasmus.exe");
#else
            writeText(repo_root / "build-host" / "wizard_erasmus", "#!/bin/sh\n");
#endif
        }
    };
    delegate.responses.push_back(CommandResult{.success = true, .stdout_output = "rebuilt", .exit_code = 0});
    delegate.responses.push_back(CommandResult{});
    delegate.responses.push_back(CommandResult{.success = true, .stdout_output = "{\"ok\":true}", .exit_code = 0});

    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    LaunchProfile profile;
    profile.preset = LaunchPreset::Codex;
    profile.wizard_bridge_mode = WizardBridgeMode::SafeFiltered;

    ASSERT_TRUE(service.ensureCodexMcpServer(wf, profile, project.string()));
    ASSERT_GE(delegate.calls.size(), 3u);
    EXPECT_EQ(delegate.calls[0].args[0], "cmake");
    EXPECT_TRUE(commandHasArg(delegate.calls[0].args, "wizard_erasmus"));
    EXPECT_TRUE(commandHasArg(delegate.calls.back().args, "wizard-codex"));
}

TEST(EnvironmentServiceTest, BroadCodexBridgeOmitsFilteredEnv) {
    ScopedTempHome temp_home;
    const std::filesystem::path repo_root = temp_home.path() / "wizard_repo";
    writeWizardRepoSkeleton(repo_root);
    ScopedCurrentPath scoped_cwd(repo_root);
    ScopedEnvVar codex_cli("WIZARD_CODEX_CLI", "/usr/bin/codex");

    TestEnvironmentDelegate delegate;
    delegate.responses.push_back(CommandResult{});
    delegate.responses.push_back(CommandResult{.success = true, .stdout_output = "{\"ok\":true}", .exit_code = 0});

    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    LaunchProfile profile;
    profile.preset = LaunchPreset::Codex;
    profile.wizard_bridge_mode = WizardBridgeMode::Broad;

    ASSERT_TRUE(service.ensureCodexMcpServer(wf, profile, ""));
    ASSERT_EQ(delegate.calls.size(), 2u);

    const auto& add_call = delegate.calls[1].args;
    EXPECT_FALSE(commandHasArg(add_call,
                               "WIZARD_CODEX_ALLOWED_TOOLS=" + defaultSafeFilteredToolsCsv()));
    EXPECT_FALSE(commandHasArg(add_call,
                               "WIZARD_CODEX_CONFIG=" + (temp_home.path() / ".codex" / "wizard-team-app-rollout.yaml").string()));
}

TEST(EnvironmentServiceTest, SafeFilteredBridgeReinstallsWhenRolloutConfigChanges) {
    ScopedTempHome temp_home;
    const std::filesystem::path repo_root = temp_home.path() / "wizard_repo";
    const std::filesystem::path project_a = temp_home.path() / "project_a";
    const std::filesystem::path project_b = temp_home.path() / "project_b";
    std::filesystem::create_directories(project_a);
    std::filesystem::create_directories(project_b);
    writeWizardRepoSkeleton(repo_root);
    ScopedCurrentPath scoped_cwd(repo_root);
    ScopedEnvVar codex_cli("WIZARD_CODEX_CLI", "/usr/bin/codex");

    {
        TestEnvironmentDelegate delegate;
        delegate.responses.push_back(CommandResult{});
        delegate.responses.push_back(CommandResult{.success = true, .stdout_output = "{\"ok\":true}", .exit_code = 0});

        team_app::EnvironmentService service(delegate);
        team_app::TeamWorkflowState wf;
        LaunchProfile profile;
        profile.preset = LaunchPreset::Codex;
        profile.wizard_bridge_mode = WizardBridgeMode::SafeFiltered;

        ASSERT_TRUE(service.ensureCodexMcpServer(wf, profile, project_a.string()));
    }

    const std::filesystem::path rollout_config = temp_home.path() / ".codex" / "wizard-team-app-rollout.yaml";
    const std::filesystem::path bridge_binary = repo_root / "build" / "wizard_erasmus.exe";
    const std::filesystem::path bridge_script = repo_root / "src" / "mcp" / "codex_bridge_server.py";
    const json installed_payload = {
        {"transport",
         {
             {"command", "python"},
             {"args", json::array({bridge_script.string()})},
             {"env",
              {
                  {"WIZARD_CODEX_BINARY", bridge_binary.string()},
                  {"WIZARD_CODEX_ALLOWED_TOOLS",
                   defaultSafeFilteredToolsCsv()},
                  {"WIZARD_CODEX_CONFIG", rollout_config.string()},
              }},
         }},
    };

    TestEnvironmentDelegate delegate;
    delegate.responses.push_back(CommandResult{
        .success = true,
        .stdout_output = installed_payload.dump(),
        .exit_code = 0,
    });
    delegate.responses.push_back(CommandResult{.success = true, .stdout_output = "{\"removed\":true}", .exit_code = 0});
    delegate.responses.push_back(CommandResult{.success = true, .stdout_output = "{\"ok\":true}", .exit_code = 0});

    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    LaunchProfile profile;
    profile.preset = LaunchPreset::Codex;
    profile.wizard_bridge_mode = WizardBridgeMode::SafeFiltered;

    ASSERT_TRUE(service.ensureCodexMcpServer(wf, profile, project_b.string()));
    ASSERT_EQ(delegate.calls.size(), 3u);
    EXPECT_TRUE(commandHasArg(delegate.calls[1].args, "remove"));
    EXPECT_TRUE(commandHasArg(delegate.calls[2].args,
                              "WIZARD_CODEX_CONFIG=" + rollout_config.string()));

    const std::string config_text = readText(rollout_config);
    const auto canonical_project_a = std::filesystem::weakly_canonical(project_a);
    const auto canonical_project_b = std::filesystem::weakly_canonical(project_b);
    EXPECT_NE(config_text.find(yamlEncodedPath(canonical_project_b)), std::string::npos);
    EXPECT_EQ(config_text.find(yamlEncodedPath(canonical_project_a)), std::string::npos);
}

TEST(EnvironmentServiceTest, SafeFilteredBridgeUsesSharedToolListFromRolloutLadder) {
    ScopedTempHome temp_home;
    const std::filesystem::path repo_root = temp_home.path() / "wizard_repo";
    const std::filesystem::path project = temp_home.path() / "project";
    std::filesystem::create_directories(project);
    const std::string custom_tools = "kb_status,project_detect,cache_stats";
    writeWizardRepoSkeleton(repo_root, custom_tools);
    ScopedCurrentPath scoped_cwd(repo_root);
    ScopedEnvVar codex_cli("WIZARD_CODEX_CLI", "/usr/bin/codex");

    TestEnvironmentDelegate delegate;
    delegate.responses.push_back(CommandResult{});
    delegate.responses.push_back(CommandResult{.success = true, .stdout_output = "{\"ok\":true}", .exit_code = 0});

    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    LaunchProfile profile;
    profile.preset = LaunchPreset::Codex;
    profile.wizard_bridge_mode = WizardBridgeMode::SafeFiltered;

    ASSERT_TRUE(service.ensureCodexMcpServer(wf, profile, project.string()));
    ASSERT_EQ(delegate.calls.size(), 2u);

    const auto& add_call = delegate.calls[1].args;
    EXPECT_TRUE(commandHasArg(add_call, "WIZARD_CODEX_ALLOWED_TOOLS=" + custom_tools));
    EXPECT_FALSE(commandHasArg(add_call,
                               "WIZARD_CODEX_ALLOWED_TOOLS=" + defaultSafeFilteredToolsCsv()));
}

TEST(EnvironmentServiceTest, ClaudeBridgePlacesServerNameBeforeEnvFlags) {
    ScopedTempHome temp_home;
    const std::filesystem::path repo_root = temp_home.path() / "wizard_repo";
    writeWizardRepoSkeleton(repo_root);
    ScopedCurrentPath scoped_cwd(repo_root);
    ScopedEnvVar claude_cli("WIZARD_CLAUDE_CLI", "/usr/bin/claude");

    TestEnvironmentDelegate delegate;
    delegate.responses.push_back(CommandResult{});
    delegate.responses.push_back(CommandResult{.success = true, .stdout_output = "added", .exit_code = 0});

    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    LaunchProfile profile;
    profile.preset = LaunchPreset::ClaudeCode;

    ASSERT_TRUE(service.ensureCodexMcpServer(wf, profile, ""));
    ASSERT_EQ(delegate.calls.size(), 2u);

    // The service canonicalizes paths, so on macOS /var → /private/var.
    const auto canonical_root = std::filesystem::canonical(repo_root);
    const auto& add_call = delegate.calls[1].args;
    ASSERT_GE(add_call.size(), 9u);
    EXPECT_EQ(add_call[0], "/usr/bin/claude");
    EXPECT_EQ(add_call[1], "mcp");
    EXPECT_EQ(add_call[2], "add");
    EXPECT_EQ(add_call[3], "wizard-claude");
    EXPECT_EQ(add_call[4], "-e");
#ifdef _WIN32
    EXPECT_EQ(add_call[5], "WIZARD_CLAUDE_BINARY=" + (canonical_root / "build" / "wizard_erasmus.exe").string());
#else
    EXPECT_EQ(add_call[5], "WIZARD_CLAUDE_BINARY=" + (canonical_root / "build-host" / "wizard_erasmus").string());
#endif
    EXPECT_EQ(add_call[6], "--");
    EXPECT_EQ(add_call[7], "python");
    EXPECT_EQ(add_call[8], (canonical_root / "src" / "mcp" / "codex_bridge_server.py").string());
}

} // namespace
