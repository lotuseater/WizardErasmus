#include <gtest/gtest.h>

#include "team_app/app_window_instance_automation_internal.h"
#include "team_app/automation_controller.h"
#include "team_app/platform_utils.h"

#include <nlohmann/json.hpp>

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <optional>
#include <string>
#include <vector>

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

std::string readFile(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        return {};
    }
    return std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
}

void writeFile(const std::filesystem::path& path, const std::string& text) {
    std::filesystem::create_directories(path.parent_path());
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    ASSERT_TRUE(out.good()) << "failed to write " << path;
    out << text;
}

json loadJsonFile(const std::filesystem::path& path) {
    const std::string text = readFile(path);
    if (text.empty()) {
        return json();
    }
    return json::parse(text);
}

std::vector<json> loadJsonLines(const std::filesystem::path& path) {
    std::vector<json> lines;
    std::ifstream in(path, std::ios::binary);
    std::string line;
    while (std::getline(in, line)) {
        if (line.empty()) {
            continue;
        }
        lines.push_back(json::parse(line));
    }
    return lines;
}

unsigned int pickNonRunningPid() {
    for (unsigned int pid = 500000u; pid < 510000u; ++pid) {
        if (!team_app::isProcessRunningPortable(pid)) {
            return pid;
        }
    }
    return 999999u;
}

std::optional<json> findBeaconEntryForPid(const json& beacon, unsigned int pid) {
    if (!beacon.is_array()) {
        return std::nullopt;
    }
    for (const auto& entry : beacon) {
        if (entry.value("pid", 0u) == pid) {
            return std::optional<json>{entry};
        }
    }
    return std::nullopt;
}

json normalizeBeaconVolatileFields(json entry) {
    entry.erase("started_at");
    entry.erase("heartbeat_ts");
    return entry;
}

struct ControllerStateStorage {
    std::string automation_prefix = "_auto";
    std::filesystem::path automation_cmd_path;
    std::filesystem::path automation_resp_path;
    std::filesystem::path automation_events_path;
    std::filesystem::path run_log_path;
    std::filesystem::path artifact_dir;
    std::filesystem::path run_artifact_dir;
    std::filesystem::path restore_state_path;
    long long auto_last_seq = -1;
    bool keep_automation_artifacts = false;
    bool headless_prompts = false;
    std::optional<bool> automation_trust_decision;

    [[nodiscard]] team_app::AutomationController::State asState() {
        return {
            automation_prefix,
            automation_cmd_path,
            automation_resp_path,
            automation_events_path,
            run_log_path,
            artifact_dir,
            run_artifact_dir,
            restore_state_path,
            auto_last_seq,
            keep_automation_artifacts,
            headless_prompts,
            automation_trust_decision,
        };
    }
};

class TestAutomationDelegate final : public team_app::AutomationController::Delegate {
public:
    [[nodiscard]] unsigned long long currentTickMs() const override { return tick_ms++; }
    [[nodiscard]] std::string currentPhaseLabel() const override { return phase; }
    [[nodiscard]] std::string buildSnapshotJson() override {
        ++full_snapshot_calls;
        return snapshot_json.dump();
    }
    [[nodiscard]] std::string buildLightweightSnapshotJson() override {
        ++lightweight_snapshot_calls;
        return lightweight_snapshot_json.dump();
    }
    [[nodiscard]] json buildChatSnapshot() const override { return chat_snapshot; }
    [[nodiscard]] std::string summaryTextUtf8() const override { return summary_text; }
    [[nodiscard]] json buildSessionPreviewSnapshot() const override { return session_preview_snapshot; }
    [[nodiscard]] json buildTerminalSnapshots() const override { return terminal_snapshots; }
    [[nodiscard]] json buildManagedTerminalSnapshot() const override {
        return managed_terminal_snapshot;
    }

    void queueTeamCreation(const std::string& task) override {
        queued_tasks.push_back(task);
    }

    void selectAgentForAutomation(const std::string& agent_id,
                                  bool switch_to_terminal) override {
        selected_agent = agent_id;
        switched_to_terminal = switch_to_terminal;
    }

    void sendTerminalForAutomation(const std::string& agent_id,
                                   const std::string& text) override {
        sent_terminal_agent = agent_id;
        sent_terminal_text = text;
    }

    [[nodiscard]] bool setAgentModelOverrideForAutomation(const std::string& agent_id,
                                                          const std::string& model,
                                                          std::string& error) override {
        const std::string resolved_agent = team_app::trimCopy(agent_id).empty()
            ? selected_agent
            : team_app::trimCopy(agent_id);
        const std::string resolved_model = team_app::trimCopy(model);
        if (resolved_agent.empty()) {
            error = "no selected agent";
            return false;
        }
        if (resolved_model.empty()) {
            error = "missing model";
            return false;
        }
        model_override_agent = resolved_agent;
        model_override_value = resolved_model;
        return true;
    }

    [[nodiscard]] bool setControlTextForAutomation(const std::string&,
                                                   const std::wstring&,
                                                   std::string&) override {
        return true;
    }

    [[nodiscard]] bool clickControlForAutomation(const std::string&,
                                                 std::string&) override {
        return true;
    }

    [[nodiscard]] bool sendKeyForAutomation(const std::string&,
                                            const std::string&,
                                            bool,
                                            bool,
                                            bool,
                                            std::string&) override {
        return true;
    }

    [[nodiscard]] bool selectComboForAutomation(const std::string&,
                                                int,
                                                std::string&) override {
        return true;
    }

    [[nodiscard]] bool setCheckForAutomation(const std::string& control,
                                             bool checked,
                                             std::string&) override {
        last_set_check_control = control;
        last_set_check_value = checked;
        return true;
    }

    [[nodiscard]] bool selectTabForAutomation(const std::string&,
                                              int,
                                              std::string&) override {
        return true;
    }

    [[nodiscard]] bool invokeAutomationAction(const std::string&,
                                              std::string&) override {
        return true;
    }

    [[nodiscard]] std::string controlTextForAutomation(const std::string&,
                                                       std::string&) override {
        return "control";
    }

    [[nodiscard]] json viewMetricsForAutomation(const std::string&,
                                                std::string&) override {
        return json::object();
    }

    [[nodiscard]] bool captureWindowForAutomation(const std::filesystem::path&,
                                                  std::string&) override {
        return true;
    }

    [[nodiscard]] std::string selectedAgentId() const override {
        return selected_agent;
    }

    [[nodiscard]] std::string selectedTerminalAgentId() const override {
        return selected_agent;
    }

    [[nodiscard]] bool ensureProjectTrust(const std::string&) override {
        return ensure_project_trust_ok;
    }

    [[nodiscard]] bool restoreSessionFromPath(const std::filesystem::path& path,
                                              bool) override {
        restored_paths.push_back(path);
        return restore_ok;
    }

    [[nodiscard]] bool setStartupProfileForAutomation(const json& request,
                                                      json& response_payload,
                                                      std::string& error_code,
                                                      std::string& error_message) override {
        startup_profile_requests.push_back(request);
        response_payload = startup_profile_response;
        error_code = startup_profile_error_code;
        error_message = startup_profile_error_message;
        return startup_profile_ok;
    }

    void refreshRecentRestoreEntries() override { ++refresh_calls; }

    [[nodiscard]] std::wstring toWideText(const std::string& text) const override {
        return std::wstring(text.begin(), text.end());
    }

    mutable unsigned long long tick_ms = 1000;
    std::string phase = "idle";
    json snapshot_json = json{{"status", "ok"}, {"snapshot", "value"}};
    json lightweight_snapshot_json = json{
        {"status", "ok"},
        {"phase", "execution"},
        {"agent_status_by_agent", json{{"worker-1", "working"}}},
    };
    json chat_snapshot = json::array();
    std::string summary_text = "summary";
    json session_preview_snapshot = json::object();
    json terminal_snapshots = json::object();
    json managed_terminal_snapshot = json::array();
    std::vector<std::string> queued_tasks;
    std::vector<std::filesystem::path> restored_paths;
    std::string selected_agent = "erasmus";
    std::string sent_terminal_agent;
    std::string sent_terminal_text;
    std::string model_override_agent;
    std::string model_override_value;
    std::string last_set_check_control;
    bool last_set_check_value = false;
    bool switched_to_terminal = false;
    bool ensure_project_trust_ok = true;
    bool restore_ok = true;
    bool startup_profile_ok = true;
    int refresh_calls = 0;
    int full_snapshot_calls = 0;
    int lightweight_snapshot_calls = 0;
    json startup_profile_response = json::object();
    std::string startup_profile_error_code;
    std::string startup_profile_error_message;
    std::vector<json> startup_profile_requests;
};

std::filesystem::path repoRoot() {
#ifdef WIZARD_REPO_ROOT
    return std::filesystem::path(WIZARD_REPO_ROOT);
#else
    return std::filesystem::current_path();
#endif
}

} // namespace

TEST(TeamAppAutomationControllerTest, InitWritesBeaconAndRefreshUpdatesHeartbeat) {
    ScopedTempDir sandbox("wizard_team_app_auto_init");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    const std::filesystem::path run_root = sandbox.path() / "runs";
    const std::filesystem::path artifact_dir = sandbox.path() / "artifacts";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", run_root.string());
    const ScopedEnvVar artifact_dir_env("WIZARD_TEAM_APP_ARTIFACT_DIR", artifact_dir.string());
    const ScopedEnvVar prefix_env("WIZARD_TEAM_APP_AUTOMATION_PREFIX", "beacon_unit");

    TestAutomationDelegate delegate;
    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0xCAFE));

    ASSERT_EQ(delegate.refresh_calls, 0);
    ASSERT_FALSE(storage.automation_cmd_path.empty());
    ASSERT_TRUE(std::filesystem::exists(storage.automation_cmd_path.parent_path()));
    ASSERT_TRUE(std::filesystem::exists(storage.automation_resp_path));
    ASSERT_TRUE(std::filesystem::exists(storage.automation_events_path));

    const std::filesystem::path beacon_path = team_app::beaconPathPortable();
    ASSERT_FALSE(std::filesystem::exists(beacon_path));

    controller.writeBeaconFile(storage.asState(), wf, static_cast<uintptr_t>(0xCAFE));
    ASSERT_EQ(delegate.refresh_calls, 0);

    ASSERT_TRUE(std::filesystem::exists(beacon_path));
    const json first_beacon = loadJsonFile(beacon_path);
    const auto first_entry = findBeaconEntryForPid(first_beacon, team_app::currentProcessIdPortable());
    ASSERT_TRUE(first_entry.has_value());
    EXPECT_EQ(first_entry->value("runtime_mode", std::string{}), "standalone");
    EXPECT_EQ(first_entry->value("session_id", std::string{}), wf.session_id);
    EXPECT_EQ(first_entry->value("cmd_path", std::string{}), storage.automation_cmd_path.string());

    const unsigned long long first_started_at =
        first_entry->value("started_at", static_cast<unsigned long long>(0));

    controller.writeBeaconFile(storage.asState(), wf, static_cast<uintptr_t>(0xCAFE));

    const json second_beacon = loadJsonFile(beacon_path);
    const auto second_entry = findBeaconEntryForPid(second_beacon, team_app::currentProcessIdPortable());
    ASSERT_TRUE(second_entry.has_value());

    EXPECT_EQ(normalizeBeaconVolatileFields(*first_entry),
              normalizeBeaconVolatileFields(*second_entry));
    EXPECT_GE(second_entry->value("started_at", static_cast<unsigned long long>(0)),
              first_started_at);

    const std::vector<json> events = loadJsonLines(storage.automation_events_path);
    ASSERT_FALSE(events.empty());
    EXPECT_EQ(events.front().value("type", std::string{}), "session_start");
}

TEST(TeamAppAutomationControllerTest, WriteBeaconFileRemovesStaleEntries) {
    ScopedTempDir sandbox("wizard_team_app_auto_stale");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());
    const ScopedEnvVar prefix_env("WIZARD_TEAM_APP_AUTOMATION_PREFIX", "stale_unit");

    const std::filesystem::path beacon_path = team_app::beaconPathPortable();
    const unsigned int stale_pid = pickNonRunningPid();
    writeFile(beacon_path,
              json::array({json{{"pid", stale_pid}, {"cmd_path", "/tmp/stale_cmd.json"}}}).dump(2));

    TestAutomationDelegate delegate;
    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x100));
    controller.writeBeaconFile(storage.asState(), wf, static_cast<uintptr_t>(0x100));

    const json beacon = loadJsonFile(beacon_path);
    ASSERT_TRUE(beacon.is_array());
    for (const auto& entry : beacon) {
        EXPECT_NE(entry.value("pid", 0u), stale_pid);
    }
    ASSERT_TRUE(findBeaconEntryForPid(beacon, team_app::currentProcessIdPortable()).has_value());
}

TEST(TeamAppAutomationControllerTest, WriteBeaconFileSanitizesInvalidUtf8WorkflowFields) {
    ScopedTempDir sandbox("wizard_team_app_auto_utf8");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    ControllerStateStorage storage;

    std::string invalid_utf8 = "prefix ";
    invalid_utf8.push_back(static_cast<char>(0xD0));
    invalid_utf8 += " suffix";
    const std::string sanitized = team_app::sanitizeUtf8(invalid_utf8);

    wf.session_title = invalid_utf8;
    wf.current_task_utf8 = invalid_utf8;
    wf.validation_result = invalid_utf8;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x201));
    EXPECT_NO_THROW(controller.writeBeaconFile(storage.asState(), wf, static_cast<uintptr_t>(0x201)));

    const json beacon = loadJsonFile(team_app::beaconPathPortable());
    const auto entry = findBeaconEntryForPid(beacon, team_app::currentProcessIdPortable());
    ASSERT_TRUE(entry.has_value());
    EXPECT_EQ(entry->value("session_title", std::string{}), sanitized);
    EXPECT_EQ(entry->at("current_task_state").value("task", std::string{}), sanitized);
    EXPECT_EQ(entry->at("result_summary").value("short_text", std::string{}), sanitized);
}

TEST(TeamAppAutomationControllerTest, ShutdownRemovesBeaconEntryAndWritesSessionEndEvent) {
    ScopedTempDir sandbox("wizard_team_app_auto_shutdown");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x200));
    wf.shutdown_reason = "wm_close";
    controller.shutdown(storage.asState(), wf);

    const json beacon = loadJsonFile(team_app::beaconPathPortable());
    EXPECT_FALSE(findBeaconEntryForPid(beacon, team_app::currentProcessIdPortable()).has_value());

    const std::vector<json> events = loadJsonLines(storage.automation_events_path);
    ASSERT_GE(events.size(), 2u);
    EXPECT_EQ(events.back().value("type", std::string{}), "session_end");
    EXPECT_EQ(events.back().value("shutdown_reason", std::string{}), "wm_close");
}

TEST(TeamAppAutomationControllerTest, CleanupArtifactsRemovesTransientDirectoryWhenRunIsClean) {
    ScopedTempDir sandbox("wizard_team_app_auto_cleanup");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    const std::filesystem::path artifact_dir = sandbox.path() / "artifact_dir";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());
    const ScopedEnvVar artifact_env("WIZARD_TEAM_APP_ARTIFACT_DIR", artifact_dir.string());

    TestAutomationDelegate delegate;
    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x300));
    ASSERT_TRUE(std::filesystem::exists(storage.artifact_dir));

    wf.phase = team_app::Phase::Idle;
    wf.shutdown_reason = "wm_close";
    wf.had_agent_errors = false;
    wf.pending_agent_resumes.clear();

    controller.cleanupArtifacts(storage.asState(), wf);

    EXPECT_FALSE(std::filesystem::exists(storage.artifact_dir));
}

TEST(TeamAppAutomationControllerTest, DifferentPrefixesUseIsolatedCommandAndResponseFiles) {
    ScopedTempDir sandbox("wizard_team_app_auto_isolation");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    const std::filesystem::path run_root = sandbox.path() / "runs";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", run_root.string());
    const ScopedEnvVar prefix_env("WIZARD_TEAM_APP_AUTOMATION_PREFIX", std::nullopt);

    TestAutomationDelegate delegate_a;
    TestAutomationDelegate delegate_b;
    team_app::AutomationController controller_a(delegate_a);
    team_app::AutomationController controller_b(delegate_b);

    team_app::TeamWorkflowState wf_a;
    team_app::TeamWorkflowState wf_b;

    ControllerStateStorage storage_a;
    ControllerStateStorage storage_b;
    storage_a.automation_prefix = "alpha";
    storage_b.automation_prefix = "beta";

    controller_a.init(storage_a.asState(), wf_a, static_cast<uintptr_t>(0x401));
    controller_b.init(storage_b.asState(), wf_b, static_cast<uintptr_t>(0x402));

    EXPECT_NE(storage_a.automation_cmd_path, storage_b.automation_cmd_path);
    EXPECT_NE(storage_a.automation_resp_path, storage_b.automation_resp_path);
    EXPECT_NE(storage_a.automation_events_path, storage_b.automation_events_path);

    writeFile(storage_a.automation_cmd_path, json{{"seq", 1}, {"cmd", "snapshot"}}.dump());
    writeFile(storage_b.automation_cmd_path, json{{"seq", 1}, {"cmd", "snapshot"}}.dump());

    controller_a.poll(storage_a.asState(), wf_a);
    controller_b.poll(storage_b.asState(), wf_b);

    const auto resp_a = loadJsonLines(storage_a.automation_resp_path);
    const auto resp_b = loadJsonLines(storage_b.automation_resp_path);
    ASSERT_FALSE(resp_a.empty());
    ASSERT_FALSE(resp_b.empty());
    EXPECT_EQ(resp_a.back().value("seq", -1), 1);
    EXPECT_EQ(resp_b.back().value("seq", -1), 1);
}

TEST(TeamAppAutomationControllerTest, ResponseLogIsCompactedToRecentTail) {
    ScopedTempDir sandbox("wizard_team_app_auto_resp_compact");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    delegate.snapshot_json = json{
        {"status", "ok"},
        {"phase", "execution"},
        {"payload", std::string(4096, 'x')},
    };
    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x455));

    for (int seq = 1; seq <= 180; ++seq) {
        writeFile(storage.automation_cmd_path, json{{"seq", seq}, {"cmd", "snapshot"}}.dump());
        controller.poll(storage.asState(), wf);
    }

    const auto responses = loadJsonLines(storage.automation_resp_path);
    ASSERT_FALSE(responses.empty());
    EXPECT_LE(responses.size(), 128u);
    EXPECT_EQ(responses.back().value("seq", -1), 180);
    EXPECT_EQ(responses.front().value("seq", -1), 180 - static_cast<int>(responses.size()) + 1);
}

TEST(TeamAppAutomationControllerTest, SetAgentModelOverrideUsesSelectedAgentWhenPayloadOmitsId) {
    ScopedTempDir sandbox("wizard_team_app_auto_model_override");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    delegate.selected_agent = "worker-7";
    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x777));

    writeFile(
        storage.automation_cmd_path,
        json{{"seq", 1}, {"cmd", "set_agent_model_override"}, {"model", "gpt-5.5"}}.dump());

    controller.poll(storage.asState(), wf);

    const auto responses = loadJsonLines(storage.automation_resp_path);
    ASSERT_FALSE(responses.empty());
    EXPECT_EQ(responses.back().value("status", std::string{}), "ok");
    EXPECT_EQ(responses.back().value("agent_id", std::string{}), "worker-7");
    EXPECT_EQ(responses.back().value("model", std::string{}), "gpt-5.5");
    EXPECT_EQ(delegate.model_override_agent, "worker-7");
    EXPECT_EQ(delegate.model_override_value, "gpt-5.5");
}

TEST(TeamAppAutomationControllerTest, SnapshotIncludesStructuredWorkflowHealthCounters) {
    ScopedTempDir sandbox("wizard_team_app_auto_structured_snapshot");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    delegate.snapshot_json = json{{"status", "ok"}, {"phase", "execution"}};
    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    wf.phase = team_app::Phase::Execution;
    wf.current_task_utf8 = "Run the large-task team workflow.";
    wf.active_worker_count = 1;
    wf.inspection_state.ready_workstream_ids = {"workstream-1"};
    wf.inspection_state.waiting_workstream_ids = {"workstream-2"};
    wf.inspection_state.blocked_workstream_ids = {"workstream-3"};
    wf.inspection_state.last_control_plane_heartbeat_tick = 4242;
    wf.inspection_state.last_wait_reason = "waiting for worker-1 to finish";
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x779));
    writeFile(storage.automation_cmd_path, json{{"seq", 1}, {"cmd", "snapshot"}}.dump());

    controller.poll(storage.asState(), wf);

    const auto responses = loadJsonLines(storage.automation_resp_path);
    ASSERT_FALSE(responses.empty());
    const json response = responses.back();
    EXPECT_EQ(response.value("status", std::string{}), "ok");
    ASSERT_TRUE(response.contains("task_state"));
    EXPECT_EQ(response["task_state"].value("ready_workstreams", 0), 1);
    EXPECT_EQ(response["task_state"].value("waiting_workstreams", 0), 1);
    EXPECT_EQ(response["task_state"].value("blocked_workstreams", 0), 1);
    ASSERT_TRUE(response.contains("health"));
    EXPECT_EQ(response["health"].value("control_plane_heartbeat_ts", 0ULL), 4242ULL);
    EXPECT_EQ(response["health"].value("control_plane_wait_reason", std::string{}),
              "waiting for worker-1 to finish");
}

TEST(TeamAppAutomationControllerTest, SnapshotLightReturnsCompactStatusWithWorkflowCounters) {
    ScopedTempDir sandbox("wizard_team_app_auto_snapshot_light");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    delegate.lightweight_snapshot_json = json{
        {"status", "ok"},
        {"phase", "execution"},
        {"agent_status_by_agent", json{{"worker-1", "working"}, {"fenrus", "reviewing"}}},
        {"selected_terminal_id", "worker-1"},
    };
    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    wf.phase = team_app::Phase::Execution;
    wf.run_mode = team_app::TeamRunMode::Full;
    wf.current_task_utf8 = "Keep the control plane responsive.";
    wf.active_worker_count = 2;
    wf.workers_done = 1;
    wf.workers_errored = 0;
    wf.trust_status = "prompt_required";
    wf.pending_trust_project = "C:/repo/untrusted";
    wf.pending_agent_resumes["worker-3"] = team_app::PendingResume{};
    wf.inspection_state.last_control_plane_heartbeat_tick = 9876;
    wf.inspection_state.last_wait_reason = "waiting for fenrus review";
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x401));
    writeFile(storage.automation_cmd_path, json{{"seq", 1}, {"cmd", "snapshot_light"}}.dump());

    controller.poll(storage.asState(), wf);

    const auto responses = loadJsonLines(storage.automation_resp_path);
    ASSERT_FALSE(responses.empty());
    const json response = responses.back();
    EXPECT_EQ(response.value("status", std::string{}), "ok");
    EXPECT_EQ(response.value("phase", std::string{}), "execution");
    EXPECT_EQ(response.value("team_mode", std::string{}), "full");
    ASSERT_TRUE(response.contains("agent_status_by_agent"));
    EXPECT_EQ(response["agent_status_by_agent"].value("worker-1", std::string{}), "working");
    ASSERT_TRUE(response.contains("task_state"));
    EXPECT_EQ(response["task_state"].value("active_worker_count", 0), 2);
    EXPECT_EQ(response["task_state"].value("pending_resumes", 0), 1);
    ASSERT_TRUE(response.contains("health"));
    EXPECT_EQ(response["health"].value("control_plane_heartbeat_ts", 0ULL), 9876ULL);
    EXPECT_EQ(response["health"].value("control_plane_wait_reason", std::string{}),
              "waiting for fenrus review");
    EXPECT_EQ(response.value("pending_resumes", 0), 1);
    EXPECT_EQ(response.value("trust_status", std::string{}), "prompt_required");
    EXPECT_EQ(response.value("pending_trust_project", std::string{}), "C:/repo/untrusted");
}

TEST(TeamAppAutomationControllerTest,
     SnapshotLightRepairsWorkerCountsFromVisibleTreeAndStatuses) {
    ScopedTempDir sandbox("wizard_team_app_auto_snapshot_light_visible_counts");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    delegate.lightweight_snapshot_json = json{
        {"status", "ok"},
        {"phase", "execution"},
        {"tree_agents",
         json::array(
             {json{{"id", "erasmus"},
                   {"children",
                    json::array({json{{"id", "fenrus"}},
                                 json{{"id", "worker-1"}},
                                 json{{"id", "worker-2"}},
                                 json{{"id", "worker-3"}},
                                 json{{"id", "worker-4"}},
                                 json{{"id", "worker-5"}}})}}})},
        {"agent_status_by_agent",
         json{{"worker-1", "done"},
              {"worker-2", "working"},
              {"worker-3", "done"},
              {"worker-4", "working"},
              {"worker-5", "working"},
              {"fenrus", "reviewing"}}},
        {"task_state", json{{"active_worker_count", 7}, {"workers_done", 0}}},
    };
    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    wf.phase = team_app::Phase::Execution;
    wf.run_mode = team_app::TeamRunMode::Full;
    wf.current_task_utf8 = "Keep the visible workflow state honest.";
    wf.active_worker_count = 7;
    wf.workers_done = 0;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x402));
    writeFile(storage.automation_cmd_path, json{{"seq", 1}, {"cmd", "snapshot_light"}}.dump());

    controller.poll(storage.asState(), wf);

    const auto responses = loadJsonLines(storage.automation_resp_path);
    ASSERT_FALSE(responses.empty());
    const json response = responses.back();
    ASSERT_TRUE(response.contains("task_state"));
    EXPECT_EQ(response["task_state"].value("active_worker_count", 0), 5);
    EXPECT_EQ(response["task_state"].value("workers_done", 0), 2);
}

TEST(TeamAppAutomationControllerTest,
     WriteBeaconFileRepairsCurrentTaskStateFromLightweightSnapshot) {
    ScopedTempDir sandbox("wizard_team_app_auto_beacon_repair");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    delegate.phase = "planning";
    delegate.lightweight_snapshot_json = json{
        {"phase", "reviewing"},
        {"team_mode", "full"},
        {"task", "Preserve the real visible team state."},
        {"session_title", "Live wrapper session"},
        {"tree_agents",
         json::array(
             {json{{"id", "erasmus"},
                   {"children",
                    json::array({json{{"id", "fenrus"}},
                                 json{{"id", "worker-1"}},
                                 json{{"id", "worker-2"}},
                                 json{{"id", "worker-3"}}})}}})},
        {"agent_status_by_agent",
         json{{"fenrus", "reviewing"},
              {"worker-1", "planning"},
              {"worker-2", "working"},
              {"worker-3", "done"}}},
        {"task_state", json{{"active_worker_count", 7}, {"workers_done", 0}}},
    };

    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    wf.phase = team_app::Phase::Planning;
    wf.run_mode = team_app::TeamRunMode::Full;
    wf.current_task_utf8 = "Stale fallback task";
    wf.session_title = "Fallback title";
    wf.active_worker_count = 7;
    wf.workers_done = 0;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x403));
    controller.writeBeaconFile(storage.asState(), wf, static_cast<uintptr_t>(0x403));

    const json beacon = loadJsonFile(team_app::beaconPathPortable());
    const auto entry = findBeaconEntryForPid(beacon, team_app::currentProcessIdPortable());
    ASSERT_TRUE(entry.has_value());
    EXPECT_EQ(entry->value("phase", std::string{}), "reviewing");
    EXPECT_EQ(entry->value("session_title", std::string{}), "Live wrapper session");
    ASSERT_TRUE(entry->contains("current_task_state"));
    EXPECT_EQ(entry->at("current_task_state").value("phase", std::string{}), "reviewing");
    EXPECT_EQ(entry->at("current_task_state").value("task", std::string{}),
              "Preserve the real visible team state.");
    EXPECT_EQ(entry->at("current_task_state").value("active_worker_count", 0), 3);
    EXPECT_EQ(entry->at("current_task_state").value("workers_done", 0), 1);
}

TEST(TeamAppAutomationControllerTest, StaleSeqWithoutRecordedResponseReturnsExplicitError) {
    ScopedTempDir sandbox("wizard_team_app_auto_stale_seq");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    ControllerStateStorage storage;
    storage.auto_last_seq = 5;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x405));
    writeFile(storage.automation_cmd_path, json{{"seq", 5}, {"cmd", "snapshot_light"}}.dump());

    controller.poll(storage.asState(), wf);

    const auto responses = loadJsonLines(storage.automation_resp_path);
    ASSERT_FALSE(responses.empty());
    const json response = responses.back();
    EXPECT_EQ(response.value("seq", -1), 5);
    EXPECT_EQ(response.value("status", std::string{}), "error");
    ASSERT_TRUE(response.contains("error"));
    EXPECT_EQ(response["error"].value("code", std::string{}), "stale_seq_without_response");

    const auto events = loadJsonLines(storage.automation_events_path);
    ASSERT_FALSE(events.empty());
    const auto it = std::find_if(events.begin(), events.end(), [](const json& entry) {
        return entry.value("type", std::string{}) == "automation_command_skip" &&
               entry.value("reason", std::string{}) == "stale_seq";
    });
    ASSERT_NE(it, events.end());
    EXPECT_EQ(it->value("seq", -1), 5);
}

TEST(TeamAppAutomationControllerTest, ProxyCommandSequenceDoesNotRegressAfterResponseCompaction) {
    ScopedTempDir sandbox("wizard_team_app_proxy_seq_floor");
    const std::filesystem::path cmd_path = sandbox.path() / "cmd.json";
    const std::filesystem::path resp_path = sandbox.path() / "resp.jsonl";
    const std::filesystem::path events_path = sandbox.path() / "events.jsonl";

    writeFile(resp_path, json{{"seq", 42}, {"status", "ok"}}.dump() + "\n");
    writeFile(cmd_path, json{{"seq", 43}, {"cmd", "inspect"}}.dump());

    team_app::instance_automation::ActiveTeamAppInstance instance;
    instance.cmd_path = cmd_path;
    instance.resp_path = resp_path;
    instance.events_path = events_path;

    json response;
    std::string error;
    const bool ok = team_app::instance_automation::sendAutomationCommandToInstance(
        instance,
        json{{"cmd", "snapshot_light"}},
        1,
        response,
        error);

    EXPECT_FALSE(ok);
    EXPECT_EQ(error, "timed out waiting for target instance response");

    const json command = loadJsonFile(cmd_path);
    const long long seq = command.value("seq", 0LL);
    EXPECT_GT(seq, 1'000'000'000'000LL);
    EXPECT_GT(seq, 43);
}

TEST(TeamAppAutomationControllerTest, InspectUsesLightweightSnapshotWhenHeavyViewsAreDisabled) {
    ScopedTempDir sandbox("wizard_team_app_auto_inspect_light");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    delegate.snapshot_json = json{{"status", "ok"}, {"phase", "execution"}, {"full", true}};
    delegate.lightweight_snapshot_json = json{
        {"status", "ok"},
        {"phase", "execution"},
        {"run_log_path", "light.jsonl"},
        {"recent_restore_sessions", json::array()},
    };
    delegate.chat_snapshot = json::array({json{{"sender", "System"}, {"text", "chat"}}});

    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    wf.phase = team_app::Phase::Execution;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x402));
    writeFile(storage.automation_cmd_path,
              json{
                  {"seq", 1},
                  {"cmd", "inspect"},
                  {"include_chat", true},
                  {"include_summary", false},
                  {"include_session_preview", false},
                  {"include_terminals", false},
              }.dump());

    controller.poll(storage.asState(), wf);

    const auto responses = loadJsonLines(storage.automation_resp_path);
    ASSERT_FALSE(responses.empty());
    const json response = responses.back();
    EXPECT_EQ(response.value("status", std::string{}), "ok");
    ASSERT_TRUE(response.contains("snapshot"));
    EXPECT_EQ(response["snapshot"].value("run_log_path", std::string{}), "light.jsonl");
    ASSERT_TRUE(response.contains("chat"));
    EXPECT_EQ(delegate.full_snapshot_calls, 0);
    EXPECT_GE(delegate.lightweight_snapshot_calls, 1);
}

TEST(TeamAppAutomationControllerTest, InspectReturnsManagedTerminalSnapshotAndRevision) {
    ScopedTempDir sandbox("wizard_team_app_auto_inspect_managed");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    delegate.lightweight_snapshot_json = json{
        {"status", "ok"},
        {"phase", "execution"},
    };
    delegate.managed_terminal_snapshot = json::array(
        {json{{"agent_id", "worker-1"},
              {"runtime_process_pid", 4242},
              {"managed_session_id", "codex-4242"},
              {"semantic_state", "codex_ready"}}});

    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x404));
    writeFile(storage.automation_cmd_path,
              json{
                  {"seq", 1},
                  {"cmd", "inspect"},
                  {"include_chat", false},
                  {"include_summary", false},
                  {"include_session_preview", false},
                  {"include_terminals", false},
                  {"include_managed_terminals", true},
              }.dump());

    controller.poll(storage.asState(), wf);

    auto responses = loadJsonLines(storage.automation_resp_path);
    ASSERT_FALSE(responses.empty());
    const json first = responses.back();
    EXPECT_EQ(first.value("status", std::string{}), "ok");
    ASSERT_TRUE(first.contains("managed_terminals_rev"));
    ASSERT_TRUE(first.contains("managed_terminals"));
    ASSERT_TRUE(first["managed_terminals"].is_array());
    ASSERT_EQ(first["managed_terminals"].size(), 1u);
    EXPECT_EQ(first["managed_terminals"][0].value("agent_id", std::string{}), "worker-1");

    writeFile(storage.automation_cmd_path,
              json{
                  {"seq", 2},
                  {"cmd", "inspect"},
                  {"include_chat", false},
                  {"include_summary", false},
                  {"include_session_preview", false},
                  {"include_terminals", false},
                  {"include_managed_terminals", true},
                  {"managed_terminals_rev", first.value("managed_terminals_rev", std::string{})},
              }.dump());

    controller.poll(storage.asState(), wf);

    responses = loadJsonLines(storage.automation_resp_path);
    ASSERT_GE(responses.size(), 2u);
    const json second = responses.back();
    EXPECT_EQ(second.value("status", std::string{}), "ok");
    EXPECT_EQ(second.value("managed_terminals_rev", std::string{}),
              first.value("managed_terminals_rev", std::string{}));
    EXPECT_FALSE(second.contains("managed_terminals"));
}

TEST(TeamAppAutomationControllerTest, SendTerminalUsesSelectedWritableManagedSession) {
    ScopedTempDir sandbox("wizard_team_app_auto_send_terminal_writable");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    delegate.selected_agent = "worker-1";
    delegate.managed_terminal_snapshot = json::array({
        json{
            {"agent_id", "worker-1"},
            {"terminal_writable", true},
            {"terminal_control_mode", "queued_turn"},
        }});

    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x404));
    writeFile(storage.automation_cmd_path,
              json{{"seq", 1}, {"cmd", "send_terminal"}, {"text", "/plan"}}.dump());

    controller.poll(storage.asState(), wf);

    auto responses = loadJsonLines(storage.automation_resp_path);
    ASSERT_FALSE(responses.empty());
    const json resp = responses.back();
    EXPECT_EQ(resp.value("status", std::string{}), "ok");
    EXPECT_EQ(resp.value("agent_id", std::string{}), "worker-1");
    EXPECT_TRUE(resp.value("terminal_writable", false));
    EXPECT_EQ(resp.value("terminal_control_mode", std::string{}), "queued_turn");
    EXPECT_EQ(delegate.sent_terminal_agent, "worker-1");
    EXPECT_EQ(delegate.sent_terminal_text, "/plan");
}

TEST(TeamAppAutomationControllerTest, SendTerminalRejectsTranscriptOnlyManagedSession) {
    ScopedTempDir sandbox("wizard_team_app_auto_send_terminal_readonly");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    delegate.selected_agent = "worker-1";
    delegate.managed_terminal_snapshot = json::array({
        json{
            {"agent_id", "worker-1"},
            {"terminal_writable", false},
            {"terminal_control_mode", "none"},
            {"terminal_view_mode", "transcript_only"},
        }});

    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x405));
    writeFile(storage.automation_cmd_path,
              json{{"seq", 1}, {"cmd", "send_terminal"}, {"text", "go on"}}.dump());

    controller.poll(storage.asState(), wf);

    auto responses = loadJsonLines(storage.automation_resp_path);
    ASSERT_FALSE(responses.empty());
    const json resp = responses.back();
    EXPECT_EQ(resp.value("status", std::string{}), "error");
    EXPECT_EQ(resp.value("msg", std::string{}), "selected terminal is not writable");
    ASSERT_TRUE(resp.contains("error"));
    EXPECT_EQ(resp["error"].value("code", std::string{}), "terminal_not_writable");
    EXPECT_FALSE(resp.value("terminal_writable", true));
    EXPECT_EQ(resp.value("terminal_control_mode", std::string{}), "none");
    EXPECT_TRUE(delegate.sent_terminal_agent.empty());
    EXPECT_TRUE(delegate.sent_terminal_text.empty());
}

TEST(TeamAppAutomationControllerTest, InspectRepairsMissingTerminalSelectionWhenTabsExist) {
    ScopedTempDir sandbox("wizard_team_app_auto_inspect_selection_repair");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    delegate.lightweight_snapshot_json = json{
        {"status", "ok"},
        {"phase", "execution"},
        {"terminal_tab_count", 3},
        {"selected_agent", ""},
        {"selected_terminal_id", ""},
        {"tree_agents", json::array({json{{"id", "erasmus"}}, json{{"id", "worker-1"}}})},
        {"agent_status_by_agent", json{{"erasmus", "working"}, {"worker-1", "working"}}},
    };

    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    wf.phase = team_app::Phase::Execution;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x403));
    writeFile(storage.automation_cmd_path,
              json{
                  {"seq", 1},
                  {"cmd", "inspect"},
                  {"include_chat", false},
                  {"include_summary", false},
                  {"include_session_preview", false},
                  {"include_terminals", false},
                  {"snapshot_rev", "unchanged"},
              }.dump());

    controller.poll(storage.asState(), wf);

    const auto responses = loadJsonLines(storage.automation_resp_path);
    ASSERT_FALSE(responses.empty());
    const json response = responses.back();
    ASSERT_TRUE(response.contains("snapshot"));
    EXPECT_EQ(response["snapshot"].value("selected_agent", std::string{}), "erasmus");
    EXPECT_EQ(response["snapshot"].value("selected_terminal_id", std::string{}), "erasmus");
}

TEST(TeamAppAutomationControllerTest, SetTerminalLowSignalUsesCheckboxAutomation) {
    ScopedTempDir sandbox("wizard_team_app_auto_terminal_low_signal");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x778));

    writeFile(
        storage.automation_cmd_path,
        json{{"seq", 1}, {"cmd", "set_terminal_low_signal"}, {"enabled", true}}.dump());

    controller.poll(storage.asState(), wf);

    const auto responses = loadJsonLines(storage.automation_resp_path);
    ASSERT_FALSE(responses.empty());
    EXPECT_EQ(responses.back().value("status", std::string{}), "ok");
    EXPECT_TRUE(responses.back().value("enabled", false));
    EXPECT_EQ(delegate.last_set_check_control, "terminal_trace");
    EXPECT_TRUE(delegate.last_set_check_value);
}

TEST(TeamAppAutomationControllerTest, SetStartupProfileUsesSharedRuntimeDelegate) {
    ScopedTempDir sandbox("wizard_team_app_auto_startup_profile");
    const std::filesystem::path tmp_root = sandbox.path() / "tmp";
    std::filesystem::create_directories(tmp_root);

    const ScopedEnvVar tmpdir("TMPDIR", tmp_root.string());
    const ScopedEnvVar temp("TEMP", tmp_root.string());
    const ScopedEnvVar tmp("TMP", tmp_root.string());

    TestAutomationDelegate delegate;
    delegate.startup_profile_response = json{
        {"team_mode", "simple"},
        {"default_profile", json{{"preset", "codex"}, {"dangerous_mode", false}}},
        {"fenrus_launcher_selection", "default"},
    };
    team_app::AutomationController controller(delegate);
    team_app::TeamWorkflowState wf;
    ControllerStateStorage storage;

    controller.init(storage.asState(), wf, static_cast<uintptr_t>(0x779));

    writeFile(
        storage.automation_cmd_path,
        json{
            {"seq", 1},
            {"cmd", "set_startup_profile"},
            {"team_mode", "simple"},
            {"launcher_preset", "codex"},
            {"dangerous_mode", false},
        }.dump());

    controller.poll(storage.asState(), wf);

    const auto responses = loadJsonLines(storage.automation_resp_path);
    ASSERT_FALSE(responses.empty());
    EXPECT_EQ(responses.back().value("status", std::string{}), "ok");
    EXPECT_EQ(responses.back().value("team_mode", std::string{}), "simple");
    ASSERT_TRUE(responses.back().contains("default_profile"));
    ASSERT_EQ(delegate.startup_profile_requests.size(), 1u);
    EXPECT_EQ(delegate.startup_profile_requests[0].value("launcher_preset", std::string{}), "codex");
    EXPECT_FALSE(delegate.startup_profile_requests[0].value("dangerous_mode", true));
}

TEST(TeamAppAutomationControllerTest, ContractSchemaAndReadmeContainV1CommandSurfaceWhenPresent) {
    const std::filesystem::path root = repoRoot();
    const std::filesystem::path schema_path =
        root / "src" / "team_app" / "docs" / "automation_contract_v1.json";
    const std::filesystem::path readme_path = root / "src" / "team_app" / "README.md";

    if (!std::filesystem::exists(schema_path) || !std::filesystem::exists(readme_path)) {
        GTEST_SKIP() << "automation v1 schema/readme not present in this workspace snapshot";
    }

    const std::string schema_text = readFile(schema_path);
    const std::string readme_text = readFile(readme_path);
    ASSERT_FALSE(schema_text.empty());
    ASSERT_FALSE(readme_text.empty());

    const json schema = json::parse(schema_text);
    ASSERT_TRUE(schema.is_object());
    ASSERT_TRUE(schema.contains("contract_version"));
    ASSERT_TRUE(schema["contract_version"].is_string());
    EXPECT_FALSE(schema["contract_version"].get<std::string>().empty());

    const std::vector<std::string> required_commands = {
        "launch_instance",
        "close_instance",
        "submit_initial_prompt",
        "submit_follow_up",
        "set_startup_profile",
        "restore_session",
    };
    const std::vector<std::string> required_actions = {
        "restore_latest_session",
        "close_app",
        "rebuild_all_instances",
    };

    for (const std::string& command : required_commands) {
        EXPECT_NE(schema_text.find(command), std::string::npos)
            << "schema missing command token: " << command;
        EXPECT_NE(readme_text.find(command), std::string::npos)
            << "README missing command token: " << command;
    }
    for (const std::string& action : required_actions) {
        EXPECT_NE(schema_text.find(action), std::string::npos)
            << "schema missing automation action token: " << action;
        EXPECT_NE(readme_text.find(action), std::string::npos)
            << "README missing automation action token: " << action;
    }
}
