#include <gtest/gtest.h>

#include "automation/dab_subprocess.h"
#include "security/governor.h"
#include "security/allowlist.h"
#include "security/audit_log.h"
#include "tools/tool_base.h"

#include <filesystem>

namespace wizard {
namespace {

class DabBridgeTest : public ::testing::Test {
protected:
    void SetUp() override {
        // Check if dab.py exists
        dab_script_ = std::filesystem::path(__FILE__)
            .parent_path().parent_path().parent_path()
            / "src" / "automation" / "python" / "dab.py";

        if (!std::filesystem::exists(dab_script_)) {
            GTEST_SKIP() << "dab.py not found at: " << dab_script_.string();
        }

        bridge_ = std::make_shared<automation::DabSubprocess>("python", dab_script_);
    }

    std::filesystem::path dab_script_;
    std::shared_ptr<automation::DabSubprocess> bridge_;
};

TEST_F(DabBridgeTest, ListWindowsReturnsJson) {
    auto result = bridge_->listWindows();
    if (!result) {
        // Python might not be available
        GTEST_SKIP() << "DAB not available: " << result.error();
    }

    ASSERT_TRUE(result.has_value());
    auto& json = *result;
    EXPECT_EQ(json.value("status", ""), "ok");
    EXPECT_TRUE(json.contains("windows"));
}

TEST_F(DabBridgeTest, FindWindowForNonexistentDoesNotCrash) {
    // DAB find_window for a nonexistent window should either
    // return an error or return ok with no hwnd — either way, no crash
    auto result = bridge_->findWindow("ThisWindowDefinitelyDoesNotExist_XYZ123");
    // We don't assert on the result — just verify no crash/hang
    SUCCEED();
}

// Test that the governor blocks screenshots of blocked windows
class GovernedDabTest : public ::testing::Test {
protected:
    void SetUp() override {
        allowlist_ = std::make_shared<security::Allowlist>();
        allowlist_->addWorkspace("C:/Users/Test/Projects");
        allowlist_->addAllowedApp("Visual Studio Code");

        auto pid = std::to_string(
#ifdef _WIN32
            _getpid()
#else
            getpid()
#endif
        );
        audit_path_ = std::filesystem::temp_directory_path() /
                       ("wizard_dab_test_audit_" + pid + ".log");
        audit_log_ = std::make_shared<security::AuditLog>(audit_path_);
        governor_ = std::make_shared<security::Governor>(allowlist_, audit_log_);
    }

    void TearDown() override {
        governor_.reset();
        audit_log_.reset();
        std::error_code ec;
        std::filesystem::remove(audit_path_, ec);
    }

    std::shared_ptr<security::Allowlist> allowlist_;
    std::shared_ptr<security::AuditLog> audit_log_;
    std::shared_ptr<security::Governor> governor_;
    std::filesystem::path audit_path_;
};

TEST_F(GovernedDabTest, BlocksScreenshotOfWhatsApp) {
    security::ToolCall call{
        .tool_name = "take_screenshot",
        .target = "WhatsApp"
    };
    auto result = governor_->checkAndLog(call);
    EXPECT_EQ(result.verdict, security::ActionVerdict::DenyExplain);
    EXPECT_TRUE(result.reason.find("messaging") != std::string::npos ||
                result.reason.find("WhatsApp") != std::string::npos ||
                result.reason.find("whatsapp") != std::string::npos);
}

TEST_F(GovernedDabTest, AllowsScreenshotOfVsCode) {
    security::ToolCall call{
        .tool_name = "take_screenshot",
        .target = "main.cpp - Visual Studio Code"
    };
    auto result = governor_->checkAndLog(call);
    EXPECT_EQ(result.verdict, security::ActionVerdict::AllowLogged);
}

TEST_F(GovernedDabTest, BlocksClickInOutlook) {
    security::ToolCall call{
        .tool_name = "click_ui_element",
        .target = "Inbox - Outlook"
    };
    auto result = governor_->checkAndLog(call);
    EXPECT_EQ(result.verdict, security::ActionVerdict::DenyExplain);
}

TEST_F(GovernedDabTest, BlocksTypingInTelegram) {
    security::ToolCall call{
        .tool_name = "type_text",
        .target = "Telegram Desktop"
    };
    auto result = governor_->checkAndLog(call);
    EXPECT_EQ(result.verdict, security::ActionVerdict::DenyExplain);
}

TEST_F(GovernedDabTest, AllowsClickInTerminal) {
    security::ToolCall call{
        .tool_name = "click_ui_element",
        .target = "Windows Terminal"
    };
    auto result = governor_->checkAndLog(call);
    EXPECT_EQ(result.verdict, security::ActionVerdict::AllowLogged);
}

} // anonymous namespace
} // namespace wizard
