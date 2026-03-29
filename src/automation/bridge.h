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
        const std::string& window_title, int hwnd,
        const std::string& output_path) = 0;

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

    // OCR text from a window (optional region)
    virtual std::expected<json, std::string> ocrWindow(
        int hwnd, int x = 0, int y = 0, int w = 0, int h = 0) = 0;

    // Run an arbitrary DAB command (for extensibility)
    virtual std::expected<json, std::string> runCommand(
        const std::string& command, const std::vector<std::string>& args) = 0;
};

} // namespace wizard::automation
