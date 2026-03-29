#pragma once

#include "automation/bridge.h"

#include <string>
#include <filesystem>

namespace wizard::automation {

// Desktop Automation Bridge implementation that spawns Python dab.py as subprocess.
// All commands go through the Security Governor BEFORE reaching this class.
class DabSubprocess : public AutomationBridge {
public:
    DabSubprocess(std::string python_cmd, std::filesystem::path dab_script);

    std::expected<json, std::string> findWindow(
        const std::string& title_pattern) override;

    std::expected<json, std::string> listWindows() override;

    std::expected<bool, std::string> screenshot(
        const std::string& window_title, int hwnd,
        const std::string& output_path) override;

    std::expected<bool, std::string> click(
        const std::string& window_title, int hwnd,
        int x, int y, bool background) override;

    std::expected<bool, std::string> typeText(
        const std::string& window_title, int hwnd,
        const std::string& text) override;

    std::expected<json, std::string> getUiTree(
        const std::string& window_title, int hwnd,
        int max_depth) override;

    std::expected<bool, std::string> sendKeys(
        const std::string& window_title, int hwnd,
        const std::string& keys) override;

    std::expected<json, std::string> ocrWindow(
        int hwnd, int x, int y, int w, int h) override;

    std::expected<json, std::string> runCommand(
        const std::string& command, const std::vector<std::string>& args) override;

private:
    // Run a DAB command and parse JSON output
    std::expected<json, std::string> runDab(
        const std::vector<std::string>& args,
        int timeout_ms = 30000) const;

    // Resolve window title to hwnd if needed
    std::expected<int, std::string> resolveHwnd(
        const std::string& title, int hwnd) const;

    std::string python_cmd_;
    std::filesystem::path dab_script_;
};

} // namespace wizard::automation
