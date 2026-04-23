#include "tools/screenshot_tool.h"
#include "tools/tool_base.h"

#include <format>
#include <filesystem>

namespace wizard::tools {

using ai::ToolResult;
using ai::json;

void registerScreenshotTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor,
    std::shared_ptr<automation::AutomationBridge> bridge) {

    auto bridge_ptr = bridge;

    registry.registerTool(makeGovernedTool(
        "take_screenshot",
        "Take a screenshot of a window identified by title or handle. "
        "Returns the path to the saved screenshot image.",
        json{
            {"type", "object"},
            {"properties", {
                {"window_title", {{"type", "string"}, {"description", "Window title (regex pattern)"}}},
                {"hwnd", {{"type", "integer"}, {"description", "Window handle (alternative to title)"}}},
                {"output_path", {{"type", "string"}, {"description", "Path to save screenshot (optional)"}}}
            }},
            {"required", json::array()}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            auto title = input.value("window_title", "");
            int hwnd = input.value("hwnd", 0);
            auto output = input.value("output_path", "");

            if (title.empty() && hwnd == 0) {
                return {false, "window_title or hwnd is required", {}};
            }

            if (output.empty()) {
                // Generate temp path
                auto temp = std::filesystem::temp_directory_path() / "wizard_screenshot.png";
                output = temp.string();
            }

            auto result = bridge_ptr->screenshot(title, hwnd, output);
            if (result) {
                return {true,
                        std::format("Screenshot saved to: {}", output),
                        {{"path", output}}};
            } else {
                return {false, result.error(), {}};
            }
        }
    ));

    registry.registerTool(makeGovernedTool(
        "dab_screenshot",
        "Governed DAB alias for taking a screenshot of a specific window handle.",
        json{
            {"type", "object"},
            {"properties", {
                {"hwnd", {{"type", "integer"}, {"description", "Window handle"}}},
                {"path", {{"type", "string"}, {"description", "Path to save screenshot"}}}
            }},
            {"required", json::array({"hwnd", "path"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            const int hwnd = input.value("hwnd", 0);
            const auto output = input.value("path", "");
            if (hwnd == 0 || output.empty()) {
                return {false, "hwnd and path are required", {}};
            }

            auto result = bridge_ptr->screenshot("", hwnd, output);
            if (!result) {
                return {false, result.error(), {}};
            }
            json payload{{"status", "ok"}, {"path", output}};
            return {true, payload.dump(), payload};
        }
    ));
}

} // namespace wizard::tools
