#include "tools/codex_profile.h"

#include <array>

namespace wizard::tools {

namespace {

constexpr std::array<std::string_view, 16> kCodexApprovedTools{{
    "kb_status",
    "search_symbols",
    "smart_context",
    "cognitive_pulse",
    "prepare_context",
    "save_memory",
    "recall_memories",
    "error_diagnosis",
    "run_cognitive_workflow",
    "tool_usage_stats",
    "record_procedure",
    "recall_procedure",
    "detect_impasse",
    "resolve_impasse",
    "recall_lessons",
    "get_project_notes",
}};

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
