#include "tools/ui_interaction_tool.h"
#include "tools/tool_base.h"

#include <format>

namespace wizard::tools {

using ai::ToolResult;
using ai::json;

void registerUiInteractionTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor,
    std::shared_ptr<automation::AutomationBridge> bridge) {

    auto bridge_ptr = bridge;

    // find_window
    registry.registerTool(makeGovernedTool(
        "find_window",
        "Find a window by title pattern (regex). Returns window handle and title.",
        json{
            {"type", "object"},
            {"properties", {
                {"window_title", {{"type", "string"}, {"description", "Regex pattern to match window title"}}}
            }},
            {"required", json::array({"window_title"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            auto title = input.value("window_title", "");
            auto result = bridge_ptr->findWindow(title);
            if (result) {
                return {true, result.value().dump(), result.value()};
            }
            return {false, result.error(), {}};
        }
    ));

    // click_ui_element
    registry.registerTool(makeGovernedTool(
        "click_ui_element",
        "Click at a position in a window. Coordinates are relative to the window.",
        json{
            {"type", "object"},
            {"properties", {
                {"window_title", {{"type", "string"}, {"description", "Window title pattern"}}},
                {"hwnd", {{"type", "integer"}, {"description", "Window handle"}}},
                {"x", {{"type", "integer"}, {"description", "X coordinate (window-relative)"}}},
                {"y", {{"type", "integer"}, {"description", "Y coordinate (window-relative)"}}},
                {"background", {{"type", "boolean"}, {"description", "Use background click (no focus steal)"}}}
            }},
            {"required", json::array({"x", "y"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            auto title = input.value("window_title", "");
            int hwnd = input.value("hwnd", 0);
            int x = input.value("x", 0);
            int y = input.value("y", 0);
            bool bg = input.value("background", false);

            auto result = bridge_ptr->click(title, hwnd, x, y, bg);
            if (result) {
                return {true, std::format("Clicked at ({}, {}) in '{}'", x, y, title), {}};
            }
            return {false, result.error(), {}};
        }
    ));

    // type_text
    registry.registerTool(makeGovernedTool(
        "type_text",
        "Type text into a window. Uses clipboard paste for reliability.",
        json{
            {"type", "object"},
            {"properties", {
                {"window_title", {{"type", "string"}, {"description", "Window title pattern"}}},
                {"hwnd", {{"type", "integer"}, {"description", "Window handle"}}},
                {"text", {{"type", "string"}, {"description", "Text to type"}}}
            }},
            {"required", json::array({"text"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            auto title = input.value("window_title", "");
            int hwnd = input.value("hwnd", 0);
            auto text = input.value("text", "");

            auto result = bridge_ptr->typeText(title, hwnd, text);
            if (result) {
                return {true, std::format("Typed {} chars into '{}'", text.size(), title), {}};
            }
            return {false, result.error(), {}};
        }
    ));

    // get_ui_tree
    registry.registerTool(makeGovernedTool(
        "get_ui_tree",
        "Get the UI element tree of a window. Useful for finding clickable elements.",
        json{
            {"type", "object"},
            {"properties", {
                {"window_title", {{"type", "string"}, {"description", "Window title pattern"}}},
                {"hwnd", {{"type", "integer"}, {"description", "Window handle"}}},
                {"max_depth", {{"type", "integer"}, {"description", "Maximum tree depth (default: 3)"}}}
            }},
            {"required", json::array({"window_title"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            auto title = input.value("window_title", "");
            int hwnd = input.value("hwnd", 0);
            int depth = input.value("max_depth", 3);

            auto result = bridge_ptr->getUiTree(title, hwnd, depth);
            if (result) {
                return {true, result.value().dump(2), result.value()};
            }
            return {false, result.error(), {}};
        }
    ));
}

} // namespace wizard::tools
