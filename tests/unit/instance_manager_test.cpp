#include <gtest/gtest.h>

#include "core/instance_manager.h"

#include <array>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>

namespace wizard::core {
namespace {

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

class FakeAutomationBridge final : public automation::AutomationBridge {
public:
    nlohmann::json find_window_result = {{"matches", nlohmann::json::array()}};

    std::expected<nlohmann::json, std::string> findWindow(const std::string&) override {
        return find_window_result;
    }

    std::expected<nlohmann::json, std::string> listWindows() override {
        return nlohmann::json{{"windows", nlohmann::json::array()}};
    }

    std::expected<bool, std::string> screenshot(const std::string&, int,
                                                const std::string&) override {
        return true;
    }

    std::expected<bool, std::string> click(const std::string&, int, int, int,
                                           bool) override {
        return true;
    }

    std::expected<bool, std::string> typeText(const std::string&, int,
                                              const std::string&) override {
        return true;
    }

    std::expected<nlohmann::json, std::string> getUiTree(const std::string&, int,
                                                         int) override {
        return nlohmann::json::object();
    }

    std::expected<bool, std::string> sendKeys(const std::string&, int,
                                              const std::string&) override {
        return true;
    }

    std::expected<nlohmann::json, std::string> ocrWindow(int, int, int, int, int) override {
        return nlohmann::json{{"text", ""}};
    }

    std::expected<nlohmann::json, std::string> runCommand(
        const std::string&, const std::vector<std::string>&) override {
        return nlohmann::json::object();
    }
};

class SqliteConnection {
public:
    explicit SqliteConnection(const std::filesystem::path& path) {
        if (sqlite3_open(path.string().c_str(), &db_) != SQLITE_OK || db_ == nullptr) {
            throw std::runtime_error("failed to open sqlite database");
        }
    }

    ~SqliteConnection() {
        if (db_ != nullptr) {
            sqlite3_close(db_);
        }
    }

    SqliteConnection(const SqliteConnection&) = delete;
    SqliteConnection& operator=(const SqliteConnection&) = delete;

    [[nodiscard]] sqlite3* get() const { return db_; }

private:
    sqlite3* db_ = nullptr;
};

std::shared_ptr<security::AuditLog> makeAuditLog(const std::filesystem::path& dir) {
    return std::make_shared<security::AuditLog>(dir / "audit.log");
}

TEST(InstanceManagerHelpersTest, InstanceStateStringRoundTrips) {
    const std::array states{
        InstanceState::Starting,
        InstanceState::Idle,
        InstanceState::Working,
        InstanceState::WaitingInput,
        InstanceState::Completed,
        InstanceState::Error,
        InstanceState::Stopped,
    };

    for (const auto state : states) {
        const auto serialized = instanceStateToString(state);
        EXPECT_EQ(instanceStateFromString(serialized), state);
    }
}

TEST(InstanceManagerHelpersTest, UnknownInstanceStateDefaultsToStarting) {
    EXPECT_EQ(instanceStateFromString("definitely-not-a-state"), InstanceState::Starting);
}

TEST(InstanceManagerHelpersTest, ClaudeInstanceToJsonSerializesStableFields) {
    ClaudeInstance instance;
    instance.id = "abc123ef";
    instance.project_path = "/tmp/project";
    instance.project_name = "project";
    instance.vscode_hwnd = 42;
    instance.state = InstanceState::WaitingInput;
    instance.current_task = "review changes";
    instance.last_output = "allow?";
    instance.screenshot_path = "/tmp/shot.png";
    instance.created_at = std::chrono::system_clock::time_point(std::chrono::milliseconds(111));
    instance.last_checked = std::chrono::system_clock::time_point(std::chrono::milliseconds(222));

    const auto json = instance.toJson();

    EXPECT_EQ(json["id"], "abc123ef");
    EXPECT_EQ(json["project_path"], "/tmp/project");
    EXPECT_EQ(json["project_name"], "project");
    EXPECT_EQ(json["vscode_hwnd"], 42);
    EXPECT_EQ(json["state"], "waiting_input");
    EXPECT_EQ(json["current_task"], "review changes");
    EXPECT_EQ(json["last_output"], "allow?");
    EXPECT_EQ(json["screenshot_path"], "/tmp/shot.png");
    EXPECT_EQ(json["created_at"], 111);
    EXPECT_EQ(json["last_checked"], 222);
}

TEST(InstanceManagerHelpersTest, TeamInfoToJsonIncludesMembersAndContext) {
    TeamInfo team;
    team.id = "t123";
    team.name = "Core";
    team.task = "Add tests";
    team.status = "active";
    team.overseer_instance_id = "wizard-main";
    team.created_at = 10;
    team.started_at = 20;
    team.completed_at = 30;
    team.result_summary = "done";
    team.members.push_back(TeamMember{
        .instance_id = "worker-1",
        .role = "worker",
        .subtask = "config",
        .status = "working",
        .progress = "halfway",
        .last_checked = 40,
    });
    team.context.push_back(TeamContextItem{
        .key = "risk",
        .value = "boundary",
        .priority = "high",
        .source_instance_id = "worker-1",
        .updated_at = 50,
    });

    const auto json = team.toJson();

    EXPECT_EQ(json["id"], "t123");
    EXPECT_EQ(json["name"], "Core");
    EXPECT_EQ(json["task"], "Add tests");
    EXPECT_EQ(json["status"], "active");
    EXPECT_EQ(json["overseer_instance_id"], "wizard-main");
    EXPECT_EQ(json["created_at"], 10);
    EXPECT_EQ(json["started_at"], 20);
    EXPECT_EQ(json["completed_at"], 30);
    EXPECT_EQ(json["result_summary"], "done");
    ASSERT_EQ(json["members"].size(), 1u);
    EXPECT_EQ(json["members"][0]["instance_id"], "worker-1");
    EXPECT_EQ(json["members"][0]["role"], "worker");
    EXPECT_EQ(json["members"][0]["subtask"], "config");
    EXPECT_EQ(json["members"][0]["status"], "working");
    EXPECT_EQ(json["members"][0]["progress"], "halfway");
    EXPECT_EQ(json["members"][0]["last_checked"], 40);
    ASSERT_EQ(json["context"].size(), 1u);
    EXPECT_EQ(json["context"][0]["key"], "risk");
    EXPECT_EQ(json["context"][0]["value"], "boundary");
    EXPECT_EQ(json["context"][0]["priority"], "high");
    EXPECT_EQ(json["context"][0]["source_instance_id"], "worker-1");
    EXPECT_EQ(json["context"][0]["updated_at"], 50);
}

TEST(InstanceManagerTest, DiscoverExistingInstancesDeduplicatesWindowsAndFindsWizard) {
    ScopedTempDir temp_dir("wizard_instance_manager_discovery");
    InstanceConfig config;
    config.shared_db_path = (temp_dir.path() / "wizard_state.db").string();

    auto bridge = std::make_shared<FakeAutomationBridge>();
    bridge->find_window_result = {
        {"matches", nlohmann::json::array({
            {
                {"hwnd", 101},
                {"title", "Review core tests - Wizard_Erasmus - Visual Studio Code"},
            },
            {
                {"hwnd", 202},
                {"title", "Fix parser bug - sandbox - Visual Studio Code"},
            },
        })},
    };

    InstanceManager manager(config, bridge, makeAuditLog(temp_dir.path()));

    manager.discoverExistingInstances();
    manager.discoverExistingInstances();

    const auto instances = manager.listInstances();
    ASSERT_EQ(instances.size(), 2u);

    EXPECT_TRUE(std::any_of(instances.begin(), instances.end(), [](const ClaudeInstance& instance) {
        return instance.vscode_hwnd == 101 &&
               instance.project_name == "Wizard_Erasmus" &&
               instance.state == InstanceState::Working;
    }));
    EXPECT_TRUE(std::any_of(instances.begin(), instances.end(), [](const ClaudeInstance& instance) {
        return instance.vscode_hwnd == 202 &&
               instance.project_name == "sandbox";
    }));

    const auto wizard = manager.wizardInstance();
    ASSERT_TRUE(wizard.has_value());
    EXPECT_EQ(wizard->vscode_hwnd, 101);
    EXPECT_EQ(wizard->project_name, "Wizard_Erasmus");
}

TEST(InstanceManagerTest, MessageQueuePersistsIncomingRowsAndMarksOutgoingRowsRead) {
    ScopedTempDir temp_dir("wizard_instance_manager_messages");
    const auto db_path = temp_dir.path() / "wizard_state.db";

    InstanceConfig config;
    config.shared_db_path = db_path.string();

    auto bridge = std::make_shared<FakeAutomationBridge>();
    InstanceManager manager(config, bridge, makeAuditLog(temp_dir.path()));

    manager.queueIncomingMessage("need review", "worker-1");

    {
        SqliteConnection db(db_path);
        sqlite3_stmt* stmt = nullptr;
        ASSERT_EQ(sqlite3_prepare_v2(
                      db.get(),
                      "SELECT content, target_instance_id, sender, read "
                      "FROM magichat_messages WHERE direction = 'incoming'",
                      -1, &stmt, nullptr),
                  SQLITE_OK);
        ASSERT_EQ(sqlite3_step(stmt), SQLITE_ROW);
        EXPECT_EQ(reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0)), std::string("need review"));
        EXPECT_EQ(reinterpret_cast<const char*>(sqlite3_column_text(stmt, 1)), std::string("worker-1"));
        EXPECT_EQ(reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2)), std::string("user"));
        EXPECT_EQ(sqlite3_column_int(stmt, 3), 0);
        EXPECT_EQ(sqlite3_step(stmt), SQLITE_DONE);
        sqlite3_finalize(stmt);

        ASSERT_EQ(sqlite3_prepare_v2(
                      db.get(),
                      "INSERT INTO magichat_messages "
                      "(direction, content, target_instance_id, sender, timestamp, read) "
                      "VALUES ('outgoing', 'done', 'worker-1', 'wizard', 1234, 0)",
                      -1, &stmt, nullptr),
                  SQLITE_OK);
        ASSERT_EQ(sqlite3_step(stmt), SQLITE_DONE);
        sqlite3_finalize(stmt);
    }

    const auto first_batch = manager.getOutgoingMessages();
    ASSERT_EQ(first_batch.size(), 1u);
    EXPECT_EQ(first_batch[0]["content"], "done");
    EXPECT_EQ(first_batch[0]["target_instance_id"], "worker-1");
    EXPECT_EQ(first_batch[0]["timestamp"], 1234);

    {
        SqliteConnection db(db_path);
        sqlite3_stmt* stmt = nullptr;
        ASSERT_EQ(sqlite3_prepare_v2(
                      db.get(),
                      "SELECT read FROM magichat_messages "
                      "WHERE direction = 'outgoing' AND content = 'done'",
                      -1, &stmt, nullptr),
                  SQLITE_OK);
        ASSERT_EQ(sqlite3_step(stmt), SQLITE_ROW);
        EXPECT_EQ(sqlite3_column_int(stmt, 0), 1);
        sqlite3_finalize(stmt);
    }

    EXPECT_TRUE(manager.getOutgoingMessages().empty());
}

}  // namespace
}  // namespace wizard::core
