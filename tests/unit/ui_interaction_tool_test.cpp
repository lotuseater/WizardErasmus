#include <gtest/gtest.h>

#include "ai/tool_registry.h"
#include "automation/bridge.h"
#include "security/allowlist.h"
#include "security/audit_log.h"
#include "security/governor.h"
#include "tools/ui_interaction_tool.h"

#include <filesystem>
#include <memory>
#include <string>

#ifdef _WIN32
#include <process.h>
#else
#include <unistd.h>
#endif

namespace wizard::tools {
namespace {

using json = automation::json;

class FakeAutomationBridge final : public automation::AutomationBridge {
public:
    std::expected<json, std::string> findWindow(const std::string&) override {
        return json{{"status", "ok"}, {"matches", json::array()}};
    }

    std::expected<json, std::string> listWindows() override {
        return json{{"status", "ok"}, {"windows", json::array()}};
    }

    std::expected<bool, std::string> screenshot(const std::string&, int, const std::string&) override {
        return true;
    }

    std::expected<bool, std::string> click(const std::string&, int, int, int, bool) override {
        return true;
    }

    std::expected<bool, std::string> typeText(const std::string&, int hwnd, const std::string& text) override {
        last_typed_hwnd = hwnd;
        last_typed_text = text;
        return true;
    }

    std::expected<json, std::string> getUiTree(const std::string&, int, int) override {
        return json{{"status", "ok"}};
    }

    std::expected<bool, std::string> sendKeys(const std::string&, int hwnd, const std::string& keys) override {
        last_send_keys_hwnd = hwnd;
        last_send_keys = keys;
        return true;
    }

    std::expected<json, std::string> ocrWindow(int, int, int, int, int) override {
        return json{{"status", "ok"}, {"text", ""}};
    }

    std::expected<json, std::string> runCommand(const std::string& command, const std::vector<std::string>& args) override {
        return json{{"status", "ok"}, {"command", command}, {"args", args}};
    }

    int last_send_keys_hwnd = 0;
    std::string last_send_keys;
    int last_typed_hwnd = 0;
    std::string last_typed_text;
};

class UiInteractionToolShortcutTest : public ::testing::Test {
protected:
    void SetUp() override {
        allowlist_ = std::make_shared<security::Allowlist>();
        auto pid = std::to_string(
#ifdef _WIN32
            _getpid()
#else
            getpid()
#endif
        );
        audit_path_ = std::filesystem::temp_directory_path() / ("wizard_ui_shortcuts_" + pid + ".log");
        audit_log_ = std::make_shared<security::AuditLog>(audit_path_);
        governor_ = std::make_shared<security::Governor>(allowlist_, audit_log_);
        bridge_ = std::make_shared<FakeAutomationBridge>();
        registerUiInteractionTools(registry_, governor_, bridge_);
    }

    void TearDown() override {
        registry_ = ai::ToolRegistry{};
        bridge_.reset();
        governor_.reset();
        audit_log_.reset();
        std::error_code ec;
        std::filesystem::remove(audit_path_, ec);
    }

    ai::ToolRegistry registry_;
    std::shared_ptr<security::Allowlist> allowlist_;
    std::shared_ptr<security::AuditLog> audit_log_;
    std::shared_ptr<security::Governor> governor_;
    std::shared_ptr<FakeAutomationBridge> bridge_;
    std::filesystem::path audit_path_;
};

TEST_F(UiInteractionToolShortcutTest, BrowserAndEditorShortcutsResolveToExpectedKeys) {
    const struct ShortcutCase {
        const char* shortcut;
        const char* expected_keys;
    } cases[] = {
        {"browser_back", "%{LEFT}"},
        {"browser_forward", "%{RIGHT}"},
        {"browser_refresh", "{F5}"},
        {"browser_devtools", "^+i"},
        {"browser_focus_console", "^+j"},
        {"browser_hard_refresh", "^+r"},
        {"browser_reopen_tab", "^+t"},
        {"browser_bookmark", "^d"},
        {"browser_inspect", "^+c"},
        {"gmail_compose", "c"},
        {"gmail_send", "^{ENTER}"},
        {"gmail_search", "/"},
        {"gmail_sent", "g t"},
        {"gmail_drafts", "g d"},
        {"gmail_star", "s"},
        {"notepadpp_replace", "^h"},
        {"notepadpp_go_to", "^g"},
        {"paint_save", "^s"},
        {"paint_save_as", "^+s"},
        {"paint_select_all", "^a"},
        {"calculator_scientific", "%2"},
        {"calculator_programmer", "%4"},
        {"calculator_clear", "{ESC}"},
        {"terminal_copy", "^+c"},
        {"terminal_prev_tab", "^+{TAB}"},
        {"terminal_split_pane", "%+d"},
        {"terminal_command_palette", "^+p"},
        {"terminal_interrupt", "^c"},
        {"terminal_enter", "{ENTER}"},
        {"terminal_clear", "^l"},
        {"terminal_select_all", "^a"},
        {"terminal_history_prev", "{UP}"},
        {"terminal_history_next", "{DOWN}"},
        {"terminal_tab_complete", "{TAB}"},
        {"powershell_copy", "^+c"},
        {"powershell_paste", "^+v"},
        {"powershell_find", "^+f"},
        {"powershell_new_tab", "^+t"},
        {"powershell_close_tab", "^+w"},
        {"powershell_prev_tab", "^+{TAB}"},
        {"powershell_next_tab", "^{TAB}"},
        {"powershell_split_pane", "%+d"},
        {"powershell_command_palette", "^+p"},
        {"powershell_interrupt", "^c"},
        {"powershell_enter", "{ENTER}"},
        {"powershell_clear", "^l"},
        {"powershell_select_all", "^a"},
        {"powershell_history_prev", "{UP}"},
        {"powershell_history_next", "{DOWN}"},
        {"powershell_tab_complete", "{TAB}"},
        {"explorer_address_bar", "%d"},
        {"explorer_new_folder", "^+n"},
        {"explorer_new_window", "^n"},
        {"vscode_toggle_terminal", "^`"},
        {"vscode_format_document", "+%f"},
        {"vscode_devtools", "^+i"},
    };

    for (const auto& entry : cases) {
        auto result = registry_.execute("dab_shortcut", {
            {"hwnd", 4242},
            {"shortcut", entry.shortcut},
        });
        ASSERT_TRUE(result.has_value()) << entry.shortcut;
        EXPECT_TRUE(result->success) << entry.shortcut;
        EXPECT_EQ(bridge_->last_send_keys_hwnd, 4242) << entry.shortcut;
        EXPECT_EQ(bridge_->last_send_keys, entry.expected_keys) << entry.shortcut;
        ASSERT_TRUE(result->structured_data.is_object()) << entry.shortcut;
        EXPECT_EQ(result->structured_data.value("shortcut", ""), entry.shortcut) << entry.shortcut;
        EXPECT_EQ(result->structured_data.value("keys", ""), entry.expected_keys) << entry.shortcut;
    }
}

TEST_F(UiInteractionToolShortcutTest, ShortcutCanChainTypingAfterShortcut) {
    auto result = registry_.execute("dab_shortcut", {
        {"hwnd", 999},
        {"shortcut", "address_bar"},
        {"then_type", "https://example.test"},
    });
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(result->success);
    EXPECT_EQ(bridge_->last_send_keys, "^l");
    EXPECT_EQ(bridge_->last_typed_hwnd, 999);
    EXPECT_EQ(bridge_->last_typed_text, "https://example.test");
}

TEST_F(UiInteractionToolShortcutTest, UnknownShortcutReturnsError) {
    auto result = registry_.execute("dab_shortcut", {
        {"hwnd", 999},
        {"shortcut", "does_not_exist"},
    });
    ASSERT_TRUE(result.has_value());
    EXPECT_FALSE(result->success);
    EXPECT_NE(result->content.find("Unknown shortcut"), std::string::npos);
}

} // anonymous namespace
} // namespace wizard::tools
