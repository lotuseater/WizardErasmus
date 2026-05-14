#include "tools/codex_profile.h"

#include <array>

namespace wizard::tools {

namespace {

constexpr auto kCodexApprovedTools = std::to_array<std::string_view>({
    "kb_status",
    "search_symbols",
    "smart_context",
    "recall_lessons",
    "get_project_notes",
    "recall_procedure",
    "cognitive_pulse",
    "prepare_context",
    "error_diagnosis",
    "tool_usage_stats",
    "project_detect",
    "codex_history_report",
    "memory_hygiene_report",
    "cache_hotspots",
    "cache_stats",
    "first_moves_predict",
    "first_moves_logic_advice",
    "first_moves_stats",
    "dab_find_window",
    "dab_window_check",
    "dab_screenshot",
    "dab_ocr",
    "dab_visual_scan",
    "dab_element_map",
    "dab_navigate",
    "dab_smart_click",
    "dab_select_dropdown",
    "dab_click",
    "dab_drag",
    "dab_bg_click",
    "dab_send_keys",
    "dab_shortcut",
    "codex_preflight",
});

} // anonymous namespace

std::span<const std::string_view> codexApprovedToolNames() {
    return kCodexApprovedTools;
}

bool isCodexApprovedTool(std::string_view tool_name) {
    for (auto approved : kCodexApprovedTools) {
        if (approved == tool_name) {
            return true;
        }
    }
    return false;
}

} // namespace wizard::tools
