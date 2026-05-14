#include "security/governor.h"

#include <nlohmann/json.hpp>
#include <spdlog/spdlog.h>

#include <set>
#include <cctype>
#include <vector>

namespace wizard::security {

namespace {

using json = nlohmann::json;

json parseInput(const ToolCall& call) {
    if (call.raw_json.empty()) return json::object();

    auto parsed = json::parse(call.raw_json, nullptr, false);
    if (!parsed.is_object()) return json::object();
    return parsed;
}

std::string getString(const json& input, const char* key) {
    if (input.contains(key) && input.at(key).is_string()) {
        return input.at(key).get<std::string>();
    }
    return {};
}

int getInt(const json& input, const char* key) {
    if (input.contains(key) && input.at(key).is_number_integer()) {
        return input.at(key).get<int>();
    }
    return 0;
}

std::vector<std::string> collectFilesystemTargets(const ToolCall& call, const json& input) {
    std::vector<std::string> targets;
    auto push = [&targets](std::string value) {
        if (!value.empty()) targets.push_back(std::move(value));
    };

    push(call.target);
    push(getString(input, "path"));
    push(getString(input, "source"));
    push(getString(input, "destination"));
    push(getString(input, "working_directory"));
    push(getString(input, "output_path"));
    return targets;
}

std::string firstNonEmpty(std::initializer_list<std::string> values) {
    for (const auto& value : values) {
        if (!value.empty()) return value;
    }
    return {};
}

bool isNumericHandleTarget(std::string_view value) {
    if (value.empty()) return false;
    return std::all_of(value.begin(), value.end(), [](unsigned char ch) {
        return std::isdigit(ch) != 0;
    });
}

} // anonymous namespace

Governor::Governor(std::shared_ptr<Allowlist> allowlist,
                   std::shared_ptr<AuditLog> audit_log)
    : allowlist_(std::move(allowlist))
    , audit_log_(std::move(audit_log)) {}

VerdictResult Governor::check(const ToolCall& call) const {
    auto category = categorize(call.tool_name);

    // Step 1: Hard blocks always checked first (cannot be overridden)
    auto block = hard_blocks_.checkPath(call.target);
    if (block) {
        return {ActionVerdict::DenyExplain, block.reason,
                std::string(HardBlocks::categoryName(block.category))};
    }

    // For window-targeting tools, check window title
    if (category == "window") {
        block = hard_blocks_.checkWindowTitle(call.target);
        if (block) {
            return {ActionVerdict::DenyExplain, block.reason,
                    std::string(HardBlocks::categoryName(block.category))};
        }
    }

    // For URL-targeting tools, check URL
    if (category == "url") {
        block = hard_blocks_.checkUrl(call.target);
        if (block) {
            return {ActionVerdict::DenyExplain, block.reason,
                    std::string(HardBlocks::categoryName(block.category))};
        }
    }

    // For process tools, check process name
    if (category == "process") {
        block = hard_blocks_.checkProcess(call.target);
        if (block) {
            return {ActionVerdict::DenyExplain, block.reason,
                    std::string(HardBlocks::categoryName(block.category))};
        }
    }

    // Step 2: Category-specific allowlist checks
    if (category == "filesystem") return checkFilesystem(call);
    if (category == "window") return checkWindow(call);
    if (category == "process") return checkProcess(call);
    if (category == "url") return checkUrl(call);

    // Unknown tool category — ask user
    return {ActionVerdict::AskUser,
            "Unknown tool category, requesting user approval",
            "unknown"};
}

VerdictResult Governor::checkAndLog(const ToolCall& call) {
    auto result = check(call);

    switch (result.verdict) {
        case ActionVerdict::Allow:
        case ActionVerdict::AllowLogged:
            audit_log_->logAllow(call.tool_name, call.target);
            break;
        case ActionVerdict::DenySilent:
        case ActionVerdict::DenyExplain:
            audit_log_->logDeny(call.tool_name, call.target, result.reason);
            break;
        case ActionVerdict::AskUser:
            // Will be logged after user responds
            break;
    }

    return result;
}

VerdictResult Governor::checkFilesystem(const ToolCall& call) const {
    namespace fs = std::filesystem;

    auto input = parseInput(call);

    // Tools that don't operate on specific files — always allowed
    static const std::set<std::string> always_allowed = {
        "kb_status", "recall_lessons", "save_lesson", "get_project_notes",
        "save_project_note", "save_knowledge", "search_knowledge",
        "search_symbols", "query_includes", "smart_context",
        "parse_build_errors", "start_lsp", "go_to_definition",
        "find_references", "get_hover", "get_diagnostics", "lsp_workspace_symbols",
        "bayesian_confidence", "update_evidence", "resolve_hypothesis",
        "multi_hypothesis", "record_procedure", "recall_procedure",
        "detect_impasse", "resolve_impasse", "calibration_stats",
        "htn_plan", "htn_register_method", "htn_execute_step",
        "htn_check_preconditions", "htn_verify_plan", "htn_list_methods",
        "cognitive_pulse", "prepare_context", "save_memory",
        "recall_memories", "error_diagnosis", "run_cognitive_workflow",
        "tool_usage_stats", "project_detect", "codex_history_report",
        "memory_hygiene_report", "cache_hotspots", "cache_stats",
        "codex_preflight", "first_moves_predict", "first_moves_logic_advice",
        "first_moves_stats"
    };
    if (always_allowed.contains(call.tool_name)) {
        return {ActionVerdict::AllowLogged, "", "filesystem"};
    }

    auto targets = collectFilesystemTargets(call, input);
    if (targets.empty()) {
        return {ActionVerdict::AllowLogged, "", "filesystem"};
    }

    for (const auto& target : targets) {
        auto block = hard_blocks_.checkPath(target);
        if (block) {
            return {ActionVerdict::DenyExplain, block.reason,
                    std::string(HardBlocks::categoryName(block.category))};
        }
        if (!allowlist_->isPathAllowed(fs::path(target))) {
            return {ActionVerdict::DenyExplain,
                    "Path is outside allowed workspaces",
                    "filesystem"};
        }
    }

    // For write operations, also check file extension
    if (call.tool_name == "write_file" || call.tool_name == "copy_file" ||
        call.tool_name == "take_screenshot") {
        auto write_target = firstNonEmpty({
            getString(input, "destination"),
            getString(input, "output_path"),
            getString(input, "path"),
            call.target
        });
        auto ext = fs::path(write_target).extension().string();
        if (!ext.empty() && !allowlist_->isFileExtensionAllowed(ext)) {
            return {ActionVerdict::AskUser,
                    "File extension not in default code file list",
                    "filesystem"};
        }
    }

    return {ActionVerdict::AllowLogged, "", "filesystem"};
}

VerdictResult Governor::checkWindow(const ToolCall& call) const {
    auto input = parseInput(call);
    int hwnd = getInt(input, "hwnd");
    auto target_fallback = isNumericHandleTarget(call.target) ? std::string{} : call.target;
    auto window_title = firstNonEmpty({
        getString(input, "window_title"),
        getString(input, "title_regex"),
        getString(input, "recover_title"),
        target_fallback
    });
    auto output_path = firstNonEmpty({getString(input, "output_path"), getString(input, "path")});

    if (!output_path.empty()) {
        auto block = hard_blocks_.checkPath(output_path);
        if (block) {
            return {ActionVerdict::DenyExplain, block.reason,
                    std::string(HardBlocks::categoryName(block.category))};
        }
        if (!allowlist_->isPathAllowed(output_path)) {
            return {ActionVerdict::DenyExplain,
                    "Path is outside allowed workspaces",
                    "filesystem"};
        }
    }

    if (window_title.empty()) {
        if (hwnd != 0) {
            return {ActionVerdict::AllowLogged, "", "window"};
        }
        return {ActionVerdict::AskUser,
                "Window title or hwnd required",
                "window"};
    }

    auto block = hard_blocks_.checkWindowTitle(window_title);
    if (block) {
        return {ActionVerdict::DenyExplain, block.reason,
                std::string(HardBlocks::categoryName(block.category))};
    }

    auto win_cat = window_classifier_.classify(window_title);

    if (win_cat == WindowCategory::IDE || win_cat == WindowCategory::Terminal) {
        return {ActionVerdict::AllowLogged, "", "window"};
    }

    if (win_cat == WindowCategory::Browser) {
        // Browser interactions need domain check — but we can't always
        // determine the domain from just a window title. Allow with logging.
        return {ActionVerdict::AllowLogged,
                "Browser window — domain check at URL level",
                "window"};
    }

    if (!allowlist_->isAppAllowed(window_title)) {
        return {ActionVerdict::AskUser,
                "Application not in allowed list",
                "window"};
    }

    return {ActionVerdict::AllowLogged, "", "window"};
}

VerdictResult Governor::checkProcess(const ToolCall& call) const {
    auto input = parseInput(call);
    auto command = firstNonEmpty({getString(input, "command"), call.target});
    auto working_directory = getString(input, "working_directory");

    auto block = hard_blocks_.checkProcess(command);
    if (block) {
        return {ActionVerdict::DenyExplain, block.reason,
                std::string(HardBlocks::categoryName(block.category))};
    }

    if (!allowlist_->isCommandAllowed(command)) {
        return {ActionVerdict::DenyExplain,
                "Command not in allowed list",
                "process"};
    }

    if (!working_directory.empty()) {
        block = hard_blocks_.checkPath(working_directory);
        if (block) {
            return {ActionVerdict::DenyExplain, block.reason,
                    std::string(HardBlocks::categoryName(block.category))};
        }
        if (!allowlist_->isPathAllowed(working_directory)) {
            return {ActionVerdict::DenyExplain,
                    "Path is outside allowed workspaces",
                    "filesystem"};
        }
    }

    return {ActionVerdict::AllowLogged, "", "process"};
}

VerdictResult Governor::checkUrl(const ToolCall& call) const {
    auto domain = UrlClassifier::extractDomain(call.target);

    if (!allowlist_->isDomainAllowed(domain)) {
        return {ActionVerdict::AskUser,
                "Domain not in allowed list: " + domain,
                "url"};
    }

    return {ActionVerdict::AllowLogged, "", "url"};
}

std::string Governor::categorize(const std::string& tool_name) const {
    // Filesystem tools (read/write files within workspace)
    if (tool_name == "browse_directory" || tool_name == "read_file" ||
        tool_name == "write_file" || tool_name == "copy_file" ||
        tool_name == "edit_file" || tool_name == "find_files" ||
        tool_name == "search_code" || tool_name == "list_directory_tree") {
        return "filesystem";
    }

    // Code analysis tools (read-only, operate on workspace files)
    if (tool_name == "extract_symbols" || tool_name == "analyze_includes" ||
        tool_name == "parse_build_errors" || tool_name == "suggest_context" ||
        tool_name == "index_project" || tool_name == "search_symbols" ||
        tool_name == "query_includes" || tool_name == "smart_context" ||
        tool_name == "kb_status" ||
        tool_name == "cognitive_pulse" || tool_name == "prepare_context" ||
        tool_name == "save_memory" || tool_name == "recall_memories" ||
        tool_name == "error_diagnosis" || tool_name == "run_cognitive_workflow" ||
        tool_name == "tool_usage_stats" || tool_name == "project_detect" ||
        tool_name == "codex_history_report" || tool_name == "memory_hygiene_report" ||
        tool_name == "cache_hotspots" || tool_name == "cache_stats" ||
        tool_name == "codex_preflight" || tool_name == "first_moves_predict" ||
        tool_name == "first_moves_logic_advice" || tool_name == "first_moves_stats" ||
        tool_name == "bayesian_confidence" || tool_name == "update_evidence" ||
        tool_name == "resolve_hypothesis" || tool_name == "multi_hypothesis" ||
        tool_name == "record_procedure" || tool_name == "recall_procedure" ||
        tool_name == "detect_impasse" || tool_name == "resolve_impasse" ||
        tool_name == "calibration_stats" ||
        tool_name == "htn_plan" || tool_name == "htn_register_method" ||
        tool_name == "htn_execute_step" || tool_name == "htn_check_preconditions" ||
        tool_name == "htn_verify_plan" || tool_name == "htn_list_methods") {
        return "filesystem";
    }

    // Git tools (operate on workspace repos — treat as filesystem)
    if (tool_name.starts_with("git_")) {
        return "filesystem";
    }

    // Memory tools (read/write to local SQLite — always allowed)
    if (tool_name == "save_lesson" || tool_name == "recall_lessons" ||
        tool_name == "save_project_note" || tool_name == "get_project_notes" ||
        tool_name == "save_knowledge" || tool_name == "search_knowledge") {
        return "filesystem";
    }

    // LSP tools (analysis, read-only)
    if (tool_name == "start_lsp" || tool_name == "go_to_definition" ||
        tool_name == "find_references" || tool_name == "get_hover" ||
        tool_name == "get_diagnostics" || tool_name == "lsp_workspace_symbols") {
        return "filesystem";
    }

    // Window/UI tools
    if (tool_name == "find_window" || tool_name == "take_screenshot" ||
        tool_name == "click_ui_element" || tool_name == "type_text" ||
        tool_name == "get_ui_tree" ||
        tool_name == "dab_find_window" || tool_name == "dab_window_check" ||
        tool_name == "dab_screenshot" || tool_name == "dab_ocr" ||
        tool_name == "dab_visual_scan" || tool_name == "dab_element_map" ||
        tool_name == "dab_navigate" || tool_name == "dab_smart_click" ||
        tool_name == "dab_select_dropdown" ||
        tool_name == "dab_click" || tool_name == "dab_drag" || tool_name == "dab_bg_click" ||
        tool_name == "dab_send_keys" || tool_name == "dab_shortcut") {
        return "window";
    }

    // Process tools
    if (tool_name == "run_process") {
        return "process";
    }

    // URL tools
    if (tool_name == "navigate_url") {
        return "url";
    }

    return "unknown";
}

} // namespace wizard::security
