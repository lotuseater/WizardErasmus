#include <gtest/gtest.h>

#include "security/governor.h"
#include "security/allowlist.h"
#include "security/audit_log.h"

#include <filesystem>
#include <fstream>
#include <string>
#include <utility>
#include <vector>

#ifdef _WIN32
#include <process.h>
#else
#include <unistd.h>
#endif

namespace wizard::security {
namespace {

class GovernorTest : public ::testing::Test {
protected:
    void SetUp() override {
        allowlist_ = std::make_shared<Allowlist>();
        allowlist_->addWorkspace("C:/Users/Test/Projects");
        allowlist_->addAllowedApp("Visual Studio Code");
        allowlist_->addAllowedApp("Windows Terminal");
        allowlist_->addAllowedDomain("localhost");
        allowlist_->addAllowedDomain("github.com");
        allowlist_->addAllowedCommand("git");
        allowlist_->addAllowedCommand("npm");

        // Create a unique temp audit log per test instance
        auto pid = std::to_string(
#ifdef _WIN32
            _getpid()
#else
            getpid()
#endif
        );
        audit_path_ = std::filesystem::temp_directory_path() /
                       ("wizard_test_audit_" + pid + ".log");
        audit_log_ = std::make_shared<AuditLog>(audit_path_);

        governor_ = std::make_unique<Governor>(allowlist_, audit_log_);
    }

    void TearDown() override {
        governor_.reset();      // destroy governor first (holds shared_ptr<AuditLog>)
        audit_log_.reset();     // now audit log file handle is released
        std::error_code ec;
        std::filesystem::remove(audit_path_, ec);  // ignore errors
    }

    std::shared_ptr<Allowlist> allowlist_;
    std::shared_ptr<AuditLog> audit_log_;
    std::unique_ptr<Governor> governor_;
    std::filesystem::path audit_path_;
};

TEST_F(GovernorTest, AllowsPathInWorkspace) {
    ToolCall call{
        .tool_name = "read_file",
        .target = "C:/Users/Test/Projects/src/main.cpp"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::AllowLogged);
}

TEST_F(GovernorTest, DeniesPathOutsideWorkspace) {
    ToolCall call{
        .tool_name = "read_file",
        .target = "C:/Windows/System32/config.sys"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::DenyExplain);
}

TEST_F(GovernorTest, DeniesSiblingWorkspaceEscape) {
    ToolCall call{
        .tool_name = "read_file",
        .target = "C:/Users/Test/Projects2/secrets.txt"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::DenyExplain);
}

TEST_F(GovernorTest, DeniesMailFileAccess) {
    ToolCall call{
        .tool_name = "read_file",
        .target = "C:/Users/Test/Projects/archive.pst"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::DenyExplain);
    EXPECT_TRUE(result.reason.find("mail") != std::string::npos ||
                result.reason.find("Mail") != std::string::npos ||
                result.reason.find(".pst") != std::string::npos);
}

TEST_F(GovernorTest, DeniesCredentialFileAccess) {
    ToolCall call{
        .tool_name = "read_file",
        .target = "C:/Users/Test/Projects/Login Data"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::DenyExplain);
}

TEST_F(GovernorTest, AllowsIdeWindow) {
    ToolCall call{
        .tool_name = "take_screenshot",
        .target = "main.cpp - Visual Studio Code"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::AllowLogged);
}

TEST_F(GovernorTest, AllowsWindowToolsByHwndWithoutTreatingHandleAsTitle) {
    ToolCall call{
        .tool_name = "dab_window_check",
        .target = "4197476",
        .raw_json = R"({"hwnd":4197476})"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::AllowLogged);
}

TEST_F(GovernorTest, AllowsDragWindowToolsByHwndWithoutTreatingHandleAsTitle) {
    ToolCall call{
        .tool_name = "dab_drag",
        .target = "4197476",
        .raw_json = R"({"hwnd":4197476,"x1":100,"y1":100,"x2":180,"y2":180})"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::AllowLogged);
}

TEST_F(GovernorTest, AllowsShortcutWindowToolsByHwndWithoutTreatingHandleAsTitle) {
    ToolCall call{
        .tool_name = "dab_shortcut",
        .target = "4197476",
        .raw_json = R"({"hwnd":4197476,"shortcut":"select_all"})"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::AllowLogged);
}

TEST_F(GovernorTest, AllowsBrowserRegexWithoutExplicitAppAllowlistEntry) {
    ToolCall call{
        .tool_name = "dab_find_window",
        .raw_json = R"json({"title_regex":"(Wizard DAB Browser Proof.*(Chrome|Edge))|((Chrome|Edge).*(Wizard DAB Browser Proof))"})json"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::AllowLogged);
}

TEST_F(GovernorTest, DeniesWhatsAppWindow) {
    ToolCall call{
        .tool_name = "take_screenshot",
        .target = "WhatsApp"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::DenyExplain);
}

TEST_F(GovernorTest, DeniesOutlookWindow) {
    ToolCall call{
        .tool_name = "find_window",
        .target = "Inbox - Outlook"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::DenyExplain);
}

TEST_F(GovernorTest, AllowsGitCommand) {
    ToolCall call{
        .tool_name = "run_process",
        .target = "git"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::AllowLogged);
}

TEST_F(GovernorTest, DeniesUnknownCommand) {
    ToolCall call{
        .tool_name = "run_process",
        .target = "format"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::DenyExplain);
}

TEST_F(GovernorTest, DeniesCommandSubstringMatch) {
    ToolCall call{
        .tool_name = "run_process",
        .target = "git-malicious"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::DenyExplain);
}

TEST_F(GovernorTest, AllowsExactAllowedDomain) {
    ToolCall call{
        .tool_name = "navigate_url",
        .target = "https://github.com/openai/openai-python"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::AllowLogged);
}

TEST_F(GovernorTest, DeniesSubstringDomainSpoof) {
    ToolCall call{
        .tool_name = "navigate_url",
        .target = "https://evilgithub.com/login"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::AskUser);
}

TEST_F(GovernorTest, AllowsCalibrationStatsWithoutApproval) {
    ToolCall call{
        .tool_name = "calibration_stats",
        .raw_json = R"({"domain":"build"})"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::AllowLogged);
}

TEST_F(GovernorTest, AllowsHtnListMethodsWithoutApproval) {
    ToolCall call{
        .tool_name = "htn_list_methods",
        .raw_json = R"({"task_name":"build_project"})"
    };
    auto result = governor_->check(call);
    EXPECT_EQ(result.verdict, ActionVerdict::AllowLogged);
}

TEST_F(GovernorTest, AllowsGovernedCodexProxyToolsWithoutApproval) {
    const std::vector<std::pair<std::string, std::string>> calls = {
        {"cognitive_pulse", R"({"user_input":"fix the build error","action_type":"debug"})"},
        {"prepare_context", R"({"task_description":"fix the build error"})"},
        {"error_diagnosis", R"({"error_text":"build failed"})"},
        {"tool_usage_stats", R"({})"},
        {"project_detect", R"({"project_root":"C:/Users/Test/Projects"})"},
        {"codex_history_report", R"({"history_path":"C:/Users/Test/.codex/history.jsonl"})"},
        {"memory_hygiene_report", R"({})"},
        {"cache_hotspots", R"({"since_days":7})"},
        {"cache_stats", R"({})"},
        {"codex_preflight", R"({"prompt":"study this repo"})"},
        {"first_moves_predict", R"({"project_root":"C:/Users/Test/Projects","prompt":"study this repo"})"},
        {"first_moves_logic_advice", R"({"project_root":"C:/Users/Test/Projects","prompt":"study this repo"})"},
        {"first_moves_stats", R"({"project_root":"C:/Users/Test/Projects"})"},
    };

    for (const auto& [tool_name, raw_json] : calls) {
        ToolCall call{.tool_name = tool_name, .raw_json = raw_json};
        auto result = governor_->check(call);
        EXPECT_EQ(result.verdict, ActionVerdict::AllowLogged) << tool_name;
    }
}

TEST_F(GovernorTest, AuditLogWritten) {
    ToolCall call{
        .tool_name = "read_file",
        .target = "C:/Users/Test/Projects/src/main.cpp"
    };
    governor_->checkAndLog(call);

    // Flush and check audit log
    audit_log_.reset();
    std::ifstream log_file(audit_path_);
    std::string content((std::istreambuf_iterator<char>(log_file)),
                         std::istreambuf_iterator<char>());
    EXPECT_TRUE(content.find("ALLOW") != std::string::npos);
    EXPECT_TRUE(content.find("read_file") != std::string::npos);
}

} // anonymous namespace
} // namespace wizard::security
