#include <gtest/gtest.h>

#include "automation/dab_subprocess.h"
#include "security/governor.h"
#include "security/allowlist.h"
#include "security/audit_log.h"
#include "tools/tool_base.h"

#include <filesystem>
#include <fstream>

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

class FakeDabBridgeTest : public ::testing::Test {
protected:
    void SetUp() override {
        temp_dir_ = std::filesystem::temp_directory_path() / "wizard_fake_dab_test";
        std::filesystem::create_directories(temp_dir_);
        log_path_ = temp_dir_ / "commands.log";
        script_path_ = temp_dir_ / "fake_dab.py";

        std::ofstream script(script_path_);
        script << R"PY(#!/usr/bin/env python3
import json
import pathlib
import sys

log_path = pathlib.Path(sys.argv[0]).with_name("commands.log")
with log_path.open("a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")

cmd = sys.argv[1]
if cmd == "find_window":
    title = sys.argv[2]
    if title == "unique":
        print(json.dumps({"status": "ok", "matches": [{"hwnd": 111, "title": "unique"}]}))
    elif title == "ambiguous":
        print(json.dumps({"status": "ok", "matches": [{"hwnd": 111, "title": "one"}, {"hwnd": 222, "title": "two"}]}))
    else:
        print(json.dumps({"status": "ok", "matches": []}))
elif cmd == "list_windows":
    print(json.dumps({"status": "ok", "windows": [{"hwnd": 321, "title": "fake"}]}))
elif cmd == "screenshot":
    print(json.dumps({"status": "ok", "hwnd": int(sys.argv[2]), "path": sys.argv[3]}))
elif cmd == "click":
    print(json.dumps({"status": "ok", "clicked": [int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])]}))
elif cmd == "bg_click":
    print(json.dumps({"status": "ok", "clicked": [int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])], "background": True}))
elif cmd == "type_text":
    print(json.dumps({"status": "ok", "text": sys.argv[3]}))
elif cmd == "send_keys":
    print(json.dumps({"status": "ok", "keys": sys.argv[3]}))
elif cmd == "tree":
    print(json.dumps({"status": "ok", "tree": {"role": "Window", "children": [{"role": "Button", "name": "Primary"}]}}))
elif cmd == "ocr":
    print(json.dumps({"status": "ok", "text": "STATE: PRIMARY CLICKED", "lines": ["STATE: PRIMARY CLICKED"]}))
elif cmd == "screen_map":
    print(json.dumps({
        "status": "ok",
        "ocr": {
            "text": "Primary Action\\nSecondary Action",
            "hotspots": [
                {"text": "Primary Action", "click": [120, 44]},
                {"text": "Secondary Action", "click": [240, 44]}
            ]
        }
    }))
elif cmd == "get_window_rect":
    print(json.dumps({"status": "ok", "left": 1, "top": 2, "right": 300, "bottom": 200}))
elif cmd == "missing_status":
    print(json.dumps({"hwnd": 777}))
elif cmd == "bad_status":
    print(json.dumps({"status": "maybe"}))
elif cmd == "fail_exit":
    print(json.dumps({"status": "error", "msg": "explicit failure"}))
    sys.exit(2)
else:
    print(json.dumps({"status": "ok"}))
)PY";
        script.close();

        bridge_ = std::make_shared<automation::DabSubprocess>("python", script_path_);
    }

    void TearDown() override {
        bridge_.reset();
        std::error_code ec;
        std::filesystem::remove_all(temp_dir_, ec);
    }

    std::vector<std::string> loggedCommands() const {
        std::ifstream log(log_path_);
        std::vector<std::string> commands;
        std::string line;
        while (std::getline(log, line)) {
            commands.push_back(line);
        }
        return commands;
    }

    std::filesystem::path temp_dir_;
    std::filesystem::path script_path_;
    std::filesystem::path log_path_;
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

TEST_F(FakeDabBridgeTest, ScreenshotByTitleResolvesSingleMatch) {
    auto result = bridge_->screenshot("unique", 0, "C:/Temp/fake.png");
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(*result);

    auto commands = loggedCommands();
    ASSERT_EQ(commands.size(), 2u);
    EXPECT_NE(commands[0].find("\"find_window\""), std::string::npos);
    EXPECT_NE(commands[0].find("\"unique\""), std::string::npos);
    EXPECT_NE(commands[1].find("\"screenshot\""), std::string::npos);
    EXPECT_NE(commands[1].find("\"111\""), std::string::npos);
}

TEST_F(FakeDabBridgeTest, ScreenshotByHwndSkipsTitleLookup) {
    auto result = bridge_->screenshot("", 222, "C:/Temp/fake.png");
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(*result);

    auto commands = loggedCommands();
    ASSERT_EQ(commands.size(), 1u);
    EXPECT_NE(commands[0].find("\"screenshot\""), std::string::npos);
    EXPECT_NE(commands[0].find("\"222\""), std::string::npos);
}

TEST_F(FakeDabBridgeTest, AmbiguousWindowTitleFailsDeterministically) {
    auto result = bridge_->screenshot("ambiguous", 0, "C:/Temp/fake.png");
    ASSERT_FALSE(result.has_value());
    EXPECT_NE(result.error().find("matched 2 windows"), std::string::npos);
}

TEST_F(FakeDabBridgeTest, MissingStatusIsRejected) {
    auto result = bridge_->runCommand("missing_status", {});
    ASSERT_FALSE(result.has_value());
    EXPECT_NE(result.error().find("status"), std::string::npos);
}

TEST_F(FakeDabBridgeTest, InvalidStatusValueIsRejected) {
    auto result = bridge_->runCommand("bad_status", {});
    ASSERT_FALSE(result.has_value());
    EXPECT_NE(result.error().find("unsupported status"), std::string::npos);
}

TEST_F(FakeDabBridgeTest, NonZeroExitIsRejected) {
    auto result = bridge_->runCommand("fail_exit", {});
    ASSERT_FALSE(result.has_value());
    EXPECT_NE(result.error().find("exited with code"), std::string::npos);
}

TEST_F(FakeDabBridgeTest, TypeTextDelegatesToDabCommand) {
    auto result = bridge_->typeText("", 111, "Wizard DAB smoke");
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(*result);

    auto commands = loggedCommands();
    ASSERT_EQ(commands.size(), 1u);
    EXPECT_NE(commands[0].find("\"type_text\""), std::string::npos);
    EXPECT_NE(commands[0].find("\"Wizard DAB smoke\""), std::string::npos);
}

TEST_F(FakeDabBridgeTest, SendKeysDelegatesToDabCommand) {
    auto result = bridge_->sendKeys("", 111, "{ESC}");
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(*result);

    auto commands = loggedCommands();
    ASSERT_EQ(commands.size(), 1u);
    EXPECT_NE(commands[0].find("\"send_keys\""), std::string::npos);
    EXPECT_NE(commands[0].find("\"{ESC}\""), std::string::npos);
}

TEST_F(FakeDabBridgeTest, OcrWindowReturnsStructuredText) {
    auto result = bridge_->ocrWindow(111, 0, 0, 0, 0);
    ASSERT_TRUE(result.has_value());
    EXPECT_EQ(result->value("text", ""), "STATE: PRIMARY CLICKED");
    ASSERT_TRUE(result->contains("lines"));
}

TEST_F(FakeDabBridgeTest, GetUiTreeReturnsStructuredPayload) {
    auto result = bridge_->getUiTree("", 111, 3);
    ASSERT_TRUE(result.has_value());
    ASSERT_TRUE(result->contains("tree"));
    EXPECT_EQ((*result)["tree"].value("role", ""), "Window");
}

TEST_F(FakeDabBridgeTest, ScreenMapCommandReturnsHotspots) {
    auto result = bridge_->runCommand("screen_map", {"111"});
    ASSERT_TRUE(result.has_value());
    ASSERT_TRUE(result->contains("ocr"));
    ASSERT_TRUE((*result)["ocr"].contains("hotspots"));
    EXPECT_EQ((*result)["ocr"]["hotspots"].size(), 2u);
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
