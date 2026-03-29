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
}

} // namespace wizard::tools
