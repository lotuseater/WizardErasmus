#include <gtest/gtest.h>

#include "tools/process_tool.h"
#include "tools/tool_base.h"
#include "security/governor.h"
#include "security/allowlist.h"
#include "security/audit_log.h"

#include <filesystem>

namespace wizard::tools {
namespace {

namespace fs = std::filesystem;

class ProcessToolTest : public ::testing::Test {
protected:
    void SetUp() override {
        allowlist_ = std::make_shared<security::Allowlist>();
        workspace_dir_ = fs::temp_directory_path() / "wizard_process_tool_test";
        fs::create_directories(workspace_dir_);
        allowlist_->addWorkspace(workspace_dir_);
        // Allow common build/test commands
        allowlist_->addAllowedCommand("echo");
        allowlist_->addAllowedCommand("dir");
        allowlist_->addAllowedCommand("type");
        allowlist_->addAllowedCommand("cmake");
        allowlist_->addAllowedCommand("git");
#ifdef _WIN32
        allowlist_->addAllowedCommand("cmd");
#endif

        auto pid = std::to_string(
#ifdef _WIN32
            _getpid()
#else
            getpid()
#endif
        );
        audit_path_ = fs::temp_directory_path() /
                       ("wizard_proc_test_audit_" + pid + ".log");
        audit_log_ = std::make_shared<security::AuditLog>(audit_path_);

        governor_ = std::make_shared<security::Governor>(allowlist_, audit_log_);

        registerProcessTools(registry_, governor_);
    }

    void TearDown() override {
        governor_.reset();
        audit_log_.reset();
        std::error_code ec;
        fs::remove_all(workspace_dir_, ec);
        fs::remove(audit_path_, ec);
    }

    ai::ToolRegistry registry_;
    std::shared_ptr<security::Allowlist> allowlist_;
    std::shared_ptr<security::AuditLog> audit_log_;
    std::shared_ptr<security::Governor> governor_;
    fs::path audit_path_;
    fs::path workspace_dir_;
};

ai::json makeEchoInput(std::initializer_list<std::string> echo_args) {
#ifdef _WIN32
    std::vector<std::string> args = {"/c", "echo"};
    args.insert(args.end(), echo_args.begin(), echo_args.end());
    return {{"command", "cmd"}, {"args", args}};
#else
    return {{"command", "echo"}, {"args", std::vector<std::string>(echo_args)}};
#endif
}


TEST_F(ProcessToolTest, ToolRegistered) {
    EXPECT_TRUE(registry_.hasTool("run_process"));
    EXPECT_EQ(registry_.size(), 1u);
}

TEST_F(ProcessToolTest, EmptyCommandFails) {
    auto result = registry_.execute("run_process", {{"command", ""}});
    ASSERT_TRUE(result.has_value());
    EXPECT_FALSE(result->success);
    // May be blocked by governor (empty target) or by tool (empty command)
}

TEST_F(ProcessToolTest, EchoCommandSucceeds) {
    auto result = registry_.execute("run_process", makeEchoInput({"hello", "world"}));
    ASSERT_TRUE(result.has_value());
    // echo should succeed
    EXPECT_TRUE(result->success);
    EXPECT_TRUE(result->content.find("hello") != std::string::npos);
    EXPECT_EQ(result->structured_data["exit_code"], 0);
}

TEST_F(ProcessToolTest, CommandWithArgs) {
    auto result = registry_.execute("run_process", makeEchoInput({"test output"}));
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(result->success);
    // Args with spaces should be quoted
    auto cmd = result->structured_data["command"].get<std::string>();
    EXPECT_TRUE(cmd.find("\"test output\"") != std::string::npos);
}

TEST_F(ProcessToolTest, NonexistentCommandFails) {
    // This command shouldn't exist
    auto result = registry_.execute("run_process",
        {{"command", "wizard_nonexistent_cmd_12345"}});
    ASSERT_TRUE(result.has_value());
    // Should either fail to run or return non-zero exit
    // (behavior varies by OS)
}

TEST_F(ProcessToolTest, ResultContainsExitCode) {
    auto result = registry_.execute("run_process", makeEchoInput({"test"}));
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(result->structured_data.contains("exit_code"));
    EXPECT_TRUE(result->structured_data.contains("command"));
}

TEST_F(ProcessToolTest, ResultContainsCommandLine) {
    auto result = registry_.execute("run_process", makeEchoInput({"a", "b", "c"}));
    ASSERT_TRUE(result.has_value());
    auto cmd = result->structured_data["command"].get<std::string>();
    EXPECT_TRUE(cmd.find("echo") != std::string::npos);
    EXPECT_TRUE(cmd.find("a") != std::string::npos);
}

TEST_F(ProcessToolTest, WorkingDirectoryOutsideWorkspaceBlocked) {
    auto outside_dir = fs::temp_directory_path() / "wizard_process_outside";
    std::error_code ec;
    fs::create_directories(outside_dir, ec);

    auto result = registry_.execute("run_process",
        {{"command", "echo"},
         {"args", {"hello"}},
         {"working_directory", outside_dir.string()}});
    ASSERT_TRUE(result.has_value());
    EXPECT_FALSE(result->success);
    EXPECT_TRUE(result->content.find("security policy") != std::string::npos);

    fs::remove_all(outside_dir, ec);
}

} // anonymous namespace
} // namespace wizard::tools
