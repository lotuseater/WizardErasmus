#pragma once

#include <string>
#include <expected>

#include <nlohmann/json.hpp>

namespace wizard::automation {

using json = nlohmann::json;

// Abstract interface for desktop automation.
// Concrete implementation uses DAB subprocess.
class AutomationBridge {
public:
    virtual ~AutomationBridge() = default;

    virtual std::expected<json, std::string> findWindow(
        const std::string& title_pattern) = 0;

    virtual std::expected<json, std::string> listWindows() = 0;

    virtual std::expected<bool, std::string> screenshot(
        const std::string& window_title, const std::string& output_path) = 0;

    virtual std::expected<bool, std::string> click(
        const std::string& window_title, int hwnd,
        int x, int y, bool background = false) = 0;

    virtual std::expected<bool, std::string> typeText(
        const std::string& window_title, int hwnd,
        const std::string& text) = 0;

    virtual std::expected<json, std::string> getUiTree(
        const std::string& window_title, int hwnd,
        int max_depth = 3) = 0;

    virtual std::expected<bool, std::string> sendKeys(
        const std::string& window_title, int hwnd,
        const std::string& keys) = 0;
};

} // namespace wizard::automation
