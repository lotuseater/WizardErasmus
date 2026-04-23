#include "tools/ui_interaction_tool.h"
#include "tools/tool_base.h"

#include <algorithm>
#include <cctype>
#include <format>
#include <optional>
#include <string>
#include <unordered_map>
#include <vector>

namespace wizard::tools {

using ai::ToolResult;
using ai::json;

namespace {

std::string lowerCopy(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char ch) {
        return static_cast<char>(std::tolower(ch));
    });
    return value;
}

std::string getString(const json& value, const char* key) {
    if (value.contains(key) && value[key].is_string()) {
        return value[key].get<std::string>();
    }
    return {};
}

std::vector<json> screenMapHotspots(const json& payload) {
    if (!payload.is_object()) {
        return {};
    }
    if (!payload.contains("ocr") || !payload["ocr"].is_object()) {
        return {};
    }
    if (!payload["ocr"].contains("hotspots") || !payload["ocr"]["hotspots"].is_array()) {
        return {};
    }
    std::vector<json> hotspots;
    for (const auto& item : payload["ocr"]["hotspots"]) {
        if (item.is_object()) {
            hotspots.push_back(item);
        }
    }
    return hotspots;
}

std::optional<json> firstWindowMatch(const json& payload) {
    if (!payload.is_object()) {
        return std::nullopt;
    }
    if (!payload.contains("matches") || !payload["matches"].is_array() || payload["matches"].empty()) {
        return std::nullopt;
    }
    const auto& first = payload["matches"].front();
    if (!first.is_object()) {
        return std::nullopt;
    }
    return std::make_optional(first);
}

ToolResult failureFromExpected(const auto& expected_result) {
    return {false, expected_result.error(), {}};
}

} // anonymous namespace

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

    registry.registerTool(makeGovernedTool(
        "dab_find_window",
        "Governed DAB alias for find_window. Returns window matches for a title regex.",
        json{
            {"type", "object"},
            {"properties", {
                {"title_regex", {{"type", "string"}, {"description", "Regex pattern to match window title"}}}
            }},
            {"required", json::array({"title_regex"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            auto result = bridge_ptr->findWindow(input.value("title_regex", ""));
            if (!result) {
                return failureFromExpected(result);
            }
            return {true, result.value().dump(), result.value()};
        }
    ));

    registry.registerTool(makeGovernedTool(
        "dab_window_check",
        "Validate a window handle and optionally recover it by title regex if it was recreated.",
        json{
            {"type", "object"},
            {"properties", {
                {"hwnd", {{"type", "integer"}, {"description", "Window handle to validate"}}},
                {"recover_title", {{"type", "string"}, {"description", "Optional title regex used to recover a recreated window"}}}
            }},
            {"required", json::array({"hwnd"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            const int hwnd = input.value("hwnd", 0);
            auto rect = bridge_ptr->runCommand("get_window_rect", {std::to_string(hwnd)});
            if (rect && rect->value("status", "") == "ok") {
                json payload{
                    {"status", "ok"},
                    {"valid", true},
                    {"hwnd", hwnd},
                    {"rect", *rect},
                };
                return {true, payload.dump(), payload};
            }

            const auto recover_title = input.value("recover_title", "");
            if (!recover_title.empty()) {
                auto recovered = bridge_ptr->findWindow(recover_title);
                if (recovered) {
                    if (auto match = firstWindowMatch(*recovered)) {
                        json payload{
                            {"status", "recovered"},
                            {"valid", true},
                            {"hwnd", (*match).value("hwnd", 0)},
                            {"title", getString(*match, "title")},
                            {"rect", (*match).value("rect", json::object())},
                            {"original_hwnd", hwnd},
                        };
                        return {true, payload.dump(), payload};
                    }
                }
            }

            json payload{
                {"status", "error"},
                {"valid", false},
                {"hwnd", hwnd},
            };
            if (!recover_title.empty()) {
                payload["recover_title"] = recover_title;
            }
            return {false, payload.dump(), payload};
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

    registry.registerTool(makeGovernedTool(
        "dab_click",
        "Governed DAB alias for a foreground click at window-relative coordinates.",
        json{
            {"type", "object"},
            {"properties", {
                {"hwnd", {{"type", "integer"}}},
                {"x", {{"type", "integer"}}},
                {"y", {{"type", "integer"}}}
            }},
            {"required", json::array({"hwnd", "x", "y"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            auto result = bridge_ptr->click("", input.value("hwnd", 0), input.value("x", 0), input.value("y", 0), false);
            if (!result) {
                return failureFromExpected(result);
            }
            json payload{{"status", "ok"}};
            return {true, payload.dump(), payload};
        }
    ));

    registry.registerTool(makeGovernedTool(
        "dab_bg_click",
        "Governed DAB alias for a background click at window-relative coordinates.",
        json{
            {"type", "object"},
            {"properties", {
                {"hwnd", {{"type", "integer"}}},
                {"x", {{"type", "integer"}}},
                {"y", {{"type", "integer"}}}
            }},
            {"required", json::array({"hwnd", "x", "y"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            auto result = bridge_ptr->click("", input.value("hwnd", 0), input.value("x", 0), input.value("y", 0), true);
            if (!result) {
                return failureFromExpected(result);
            }
            json payload{{"status", "ok"}};
            return {true, payload.dump(), payload};
        }
    ));

    registry.registerTool(makeGovernedTool(
        "dab_drag",
        "Governed DAB alias for dragging between two window-relative coordinates.",
        json{
            {"type", "object"},
            {"properties", {
                {"hwnd", {{"type", "integer"}}},
                {"x1", {{"type", "integer"}}},
                {"y1", {{"type", "integer"}}},
                {"x2", {{"type", "integer"}}},
                {"y2", {{"type", "integer"}}}
            }},
            {"required", json::array({"hwnd", "x1", "y1", "x2", "y2"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            auto result = bridge_ptr->runCommand(
                "drag",
                {
                    std::to_string(input.value("hwnd", 0)),
                    std::to_string(input.value("x1", 0)),
                    std::to_string(input.value("y1", 0)),
                    std::to_string(input.value("x2", 0)),
                    std::to_string(input.value("y2", 0)),
                });
            if (!result) {
                return failureFromExpected(result);
            }
            json payload{
                {"status", result->value("status", "ok")},
                {"from", json::array({input.value("x1", 0), input.value("y1", 0)})},
                {"to", json::array({input.value("x2", 0), input.value("y2", 0)})},
            };
            return {true, payload.dump(), payload};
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

    registry.registerTool(makeGovernedTool(
        "dab_send_keys",
        "Governed DAB alias for sending keystrokes to a window.",
        json{
            {"type", "object"},
            {"properties", {
                {"hwnd", {{"type", "integer"}}},
                {"keys", {{"type", "string"}}}
            }},
            {"required", json::array({"hwnd", "keys"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            auto result = bridge_ptr->sendKeys("", input.value("hwnd", 0), input.value("keys", ""));
            if (!result) {
                return failureFromExpected(result);
            }
            json payload{{"status", "ok"}};
            return {true, payload.dump(), payload};
        }
    ));

    registry.registerTool(makeGovernedTool(
        "dab_shortcut",
        "Governed DAB alias for common named keyboard shortcuts.",
        json{
            {"type", "object"},
            {"properties", {
                {"hwnd", {{"type", "integer"}}},
                {"shortcut", {{"type", "string"}}},
                {"then_type", {{"type", "string"}}}
            }},
            {"required", json::array({"hwnd", "shortcut"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            static const std::unordered_map<std::string, std::string> shortcuts{
                {"select_all", "^a"},
                {"copy", "^c"},
                {"paste", "^v"},
                {"cut", "^x"},
                {"undo", "^z"},
                {"redo", "^y"},
                {"save", "^s"},
                {"save_as", "^+s"},
                {"save_all", "^+s"},
                {"open", "^o"},
                {"find", "^f"},
                {"replace", "^h"},
                {"new", "^n"},
                {"new_tab", "^t"},
                {"close_tab", "^w"},
                {"next_tab", "^{TAB}"},
                {"prev_tab", "^+{TAB}"},
                {"refresh", "{F5}"},
                {"browser_refresh", "{F5}"},
                {"browser_back", "%{LEFT}"},
                {"browser_forward", "%{RIGHT}"},
                {"address_bar", "^l"},
                {"browser_find", "^f"},
                {"browser_devtools", "^+i"},
                {"browser_focus_console", "^+j"},
                {"browser_toggle_device_toolbar", "^+m"},
                {"browser_view_source", "^u"},
                {"browser_history", "^h"},
                {"browser_downloads", "^j"},
                {"browser_hard_refresh", "^+r"},
                {"browser_open_file", "^o"},
                {"browser_reopen_tab", "^+t"},
                {"browser_bookmark", "^d"},
                {"browser_home", "%{HOME}"},
                {"browser_inspect", "^+c"},
                {"browser_task_manager", "+{ESC}"},
                {"gmail_compose", "c"},
                {"gmail_send", "^{ENTER}"},
                {"gmail_search", "/"},
                {"gmail_reply", "r"},
                {"gmail_archive", "e"},
                {"gmail_refresh", "u"},
                {"gmail_inbox", "g i"},
                {"gmail_sent", "g t"},
                {"gmail_drafts", "g d"},
                {"gmail_star", "s"},
                {"browser_new_tab", "^t"},
                {"browser_close_tab", "^w"},
                {"browser_next_tab", "^{TAB}"},
                {"browser_prev_tab", "^+{TAB}"},
                {"notepadpp_search", "^f"},
                {"notepadpp_replace", "^h"},
                {"notepadpp_new_tab", "^n"},
                {"notepadpp_close_tab", "^w"},
                {"notepadpp_save_all", "^+s"},
                {"notepadpp_go_to", "^g"},
                {"notepadpp_duplicate_line", "^d"},
                {"paint_undo", "^z"},
                {"paint_redo", "^y"},
                {"paint_save", "^s"},
                {"paint_save_as", "^+s"},
                {"paint_select_all", "^a"},
                {"calculator_standard", "%1"},
                {"calculator_scientific", "%2"},
                {"calculator_graphing", "%3"},
                {"calculator_programmer", "%4"},
                {"calculator_date", "%5"},
                {"calculator_converter", "%6"},
                {"calculator_history", "^h"},
                {"calculator_clear", "{ESC}"},
                {"terminal_copy", "^+c"},
                {"terminal_paste", "^+v"},
                {"terminal_find", "^+f"},
                {"terminal_new_tab", "^+t"},
                {"terminal_close_tab", "^+w"},
                {"terminal_prev_tab", "^+{TAB}"},
                {"terminal_next_tab", "^{TAB}"},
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
                {"explorer_back", "%{LEFT}"},
                {"explorer_forward", "%{RIGHT}"},
                {"explorer_up", "%{UP}"},
                {"explorer_refresh", "{F5}"},
                {"explorer_address_bar", "%d"},
                {"explorer_search", "^e"},
                {"explorer_new_folder", "^+n"},
                {"explorer_new_window", "^n"},
                {"explorer_rename", "{F2}"},
                {"command_palette", "^+p"},
                {"quick_open", "^p"},
                {"vscode_command_palette", "^+p"},
                {"vscode_quick_open", "^p"},
                {"vscode_toggle_terminal", "^`"},
                {"vscode_toggle_sidebar", "^b"},
                {"vscode_new_terminal", "^+`"},
                {"vscode_save_all", "^k ^s"},
                {"vscode_next_tab", "^{TAB}"},
                {"vscode_prev_tab", "^+{TAB}"},
                {"vscode_search", "^+f"},
                {"vscode_replace", "^h"},
                {"vscode_format_document", "+%f"},
                {"vscode_settings", "^,"},
                {"vscode_devtools", "^+i"},
                {"escape", "{ESC}"},
                {"enter", "{ENTER}"},
                {"close_window", "%{F4}"},
            };

            const auto shortcut = lowerCopy(input.value("shortcut", ""));
            auto it = shortcuts.find(shortcut);
            if (it == shortcuts.end()) {
                return {false, std::format("Unknown shortcut '{}'", shortcut), {}};
            }

            auto result = bridge_ptr->sendKeys("", input.value("hwnd", 0), it->second);
            if (!result) {
                return failureFromExpected(result);
            }
            const auto then_type = input.value("then_type", "");
            if (!then_type.empty()) {
                auto type_result = bridge_ptr->typeText("", input.value("hwnd", 0), then_type);
                if (!type_result) {
                    return failureFromExpected(type_result);
                }
            }
            json payload{
                {"status", "ok"},
                {"shortcut", shortcut},
                {"keys", it->second},
            };
            return {true, payload.dump(), payload};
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
            {"required", json::array()}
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

    registry.registerTool(makeGovernedTool(
        "dab_ocr",
        "Governed DAB OCR wrapper for a window or a specific region.",
        json{
            {"type", "object"},
            {"properties", {
                {"hwnd", {{"type", "integer"}}},
                {"x", {{"type", "integer"}}},
                {"y", {{"type", "integer"}}},
                {"w", {{"type", "integer"}}},
                {"h", {{"type", "integer"}}}
            }},
            {"required", json::array({"hwnd"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            auto result = bridge_ptr->ocrWindow(
                input.value("hwnd", 0),
                input.value("x", 0),
                input.value("y", 0),
                input.value("w", 0),
                input.value("h", 0));
            if (!result) {
                return failureFromExpected(result);
            }
            return {true, result.value().dump(), result.value()};
        }
    ));

    registry.registerTool(makeGovernedTool(
        "dab_visual_scan",
        "Governed DAB visual scan using screen_map to capture OCR hotspots and window metadata.",
        json{
            {"type", "object"},
            {"properties", {
                {"hwnd", {{"type", "integer"}}}
            }},
            {"required", json::array({"hwnd"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            auto result = bridge_ptr->runCommand("screen_map", {std::to_string(input.value("hwnd", 0))});
            if (!result) {
                return failureFromExpected(result);
            }
            return {true, result.value().dump(), result.value()};
        }
    ));

    registry.registerTool(makeGovernedTool(
        "dab_element_map",
        "Governed DAB element-map wrapper derived from screen_map OCR hotspots.",
        json{
            {"type", "object"},
            {"properties", {
                {"hwnd", {{"type", "integer"}}},
                {"filter", {{"type", "string"}}},
                {"category", {{"type", "string"}}}
            }},
            {"required", json::array({"hwnd"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            auto result = bridge_ptr->runCommand("screen_map", {std::to_string(input.value("hwnd", 0))});
            if (!result) {
                return failureFromExpected(result);
            }
            auto hotspots = screenMapHotspots(*result);
            const auto filter = lowerCopy(input.value("filter", ""));
            std::vector<json> filtered;
            for (const auto& hotspot : hotspots) {
                const auto text = getString(hotspot, "text");
                if (!filter.empty() && lowerCopy(text).find(filter) == std::string::npos) {
                    continue;
                }
                filtered.push_back(hotspot);
            }
            json payload{
                {"status", "ok"},
                {"total_elements", static_cast<int>(filtered.size())},
                {"elements", filtered},
            };
            return {true, payload.dump(), payload};
        }
    ));

    registry.registerTool(makeGovernedTool(
        "dab_navigate",
        "Governed DAB keyboard-navigation helper for common VS Code targets.",
        json{
            {"type", "object"},
            {"properties", {
                {"hwnd", {{"type", "integer"}}},
                {"target", {{"type", "string"}}},
                {"then_type", {{"type", "string"}}}
            }},
            {"required", json::array({"hwnd", "target"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            static const std::unordered_map<std::string, std::string> nav_keys{
                {"terminal", "^`"},
                {"editor", "^1"},
                {"sidebar", "^b"},
                {"problems", "^+m"},
                {"output", "^+u"},
                {"explorer", "^+e"},
                {"search", "^+f"},
                {"git", "^+g"},
                {"extensions", "^+x"},
                {"command_palette", "^+p"},
                {"quick_open", "^p"},
                {"next_tab", "^{TAB}"},
                {"prev_tab", "^+{TAB}"},
                {"split", "^\\"},
                {"close_tab", "^w"},
                {"new_terminal", "^+`"},
                {"save", "^s"},
                {"save_all", "^k ^s"},
            };

            const auto target = lowerCopy(input.value("target", ""));
            auto it = nav_keys.find(target);
            if (it == nav_keys.end()) {
                return {false, std::format("Unknown navigation target '{}'", target), {}};
            }

            auto key_result = bridge_ptr->sendKeys("", input.value("hwnd", 0), it->second);
            if (!key_result) {
                return failureFromExpected(key_result);
            }
            const auto then_type = input.value("then_type", "");
            if (!then_type.empty()) {
                auto type_result = bridge_ptr->typeText("", input.value("hwnd", 0), then_type);
                if (!type_result) {
                    return failureFromExpected(type_result);
                }
            }
            json payload{
                {"status", "ok"},
                {"target", target},
                {"keys", it->second},
            };
            return {true, payload.dump(), payload};
        }
    ));

    registry.registerTool(makeGovernedTool(
        "dab_smart_click",
        "Governed DAB OCR-hotspot click helper based on screen_map output.",
        json{
            {"type", "object"},
            {"properties", {
                {"hwnd", {{"type", "integer"}}},
                {"text", {{"type", "string"}}},
                {"occurrence", {{"type", "integer"}}}
            }},
            {"required", json::array({"hwnd", "text"})}
        },
        governor,
        [bridge_ptr](const json& input) -> ToolResult {
            auto result = bridge_ptr->runCommand("screen_map", {std::to_string(input.value("hwnd", 0))});
            if (!result) {
                return failureFromExpected(result);
            }
            const auto target = lowerCopy(input.value("text", ""));
            const int occurrence = std::max(1, input.value("occurrence", 1));
            auto hotspots = screenMapHotspots(*result);
            std::vector<json> matches;
            for (const auto& hotspot : hotspots) {
                const auto text = lowerCopy(getString(hotspot, "text"));
                if (text == target) {
                    matches.push_back(hotspot);
                }
            }
            if (matches.empty()) {
                for (const auto& hotspot : hotspots) {
                    const auto text = lowerCopy(getString(hotspot, "text"));
                    if (!target.empty() && text.find(target) != std::string::npos) {
                        matches.push_back(hotspot);
                    }
                }
            }
            if (matches.empty()) {
                json payload{
                    {"status", "not_found"},
                    {"available_elements", hotspots},
                };
                return {false, payload.dump(), payload};
            }

            const auto& chosen = matches[std::min(static_cast<std::size_t>(occurrence - 1), matches.size() - 1)];
            if (!chosen.contains("click") || !chosen["click"].is_array() || chosen["click"].size() < 2) {
                return {false, "screen_map hotspot missing click coordinates", {}};
            }
            const int x = chosen["click"][0].get<int>();
            const int y = chosen["click"][1].get<int>();
            auto click_result = bridge_ptr->click("", input.value("hwnd", 0), x, y, false);
            if (!click_result) {
                return failureFromExpected(click_result);
            }
            json payload{
                {"status", "ok"},
                {"clicked", getString(chosen, "text")},
                {"coordinates", json::array({x, y})},
                {"total_matches", static_cast<int>(matches.size())},
            };
            return {true, payload.dump(), payload};
        }
    ));
}

} // namespace wizard::tools
