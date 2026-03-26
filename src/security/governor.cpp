#include "security/governor.h"

#include <spdlog/spdlog.h>
#include <set>

namespace wizard::security {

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

    // Tools that don't operate on specific files — always allowed
    static const std::set<std::string> always_allowed = {
        "kb_status", "recall_lessons", "save_lesson", "get_project_notes",
        "save_project_note", "save_knowledge", "search_knowledge",
        "search_symbols", "query_includes", "smart_context",
        "parse_build_errors", "start_lsp", "go_to_definition",
        "find_references", "get_hover", "get_diagnostics", "lsp_workspace_symbols"
    };
    if (always_allowed.contains(call.tool_name)) {
        return {ActionVerdict::AllowLogged, "", "filesystem"};
    }

    // Empty target — allow for tools that derive path from their own logic
    if (call.target.empty()) {
        return {ActionVerdict::AllowLogged, "", "filesystem"};
    }

    if (!allowlist_->isPathAllowed(fs::path(call.target))) {
        return {ActionVerdict::DenyExplain,
                "Path is outside allowed workspaces",
                "filesystem"};
    }

    // For write operations, also check file extension
    if (call.tool_name == "write_file" || call.tool_name == "copy_file") {
        auto ext = fs::path(call.target).extension().string();
        if (!ext.empty() && !allowlist_->isFileExtensionAllowed(ext)) {
            return {ActionVerdict::AskUser,
                    "File extension not in default code file list",
                    "filesystem"};
        }
    }

    return {ActionVerdict::AllowLogged, "", "filesystem"};
}

VerdictResult Governor::checkWindow(const ToolCall& call) const {
    auto win_cat = window_classifier_.classify(call.target);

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

    if (!allowlist_->isAppAllowed(call.target)) {
        return {ActionVerdict::AskUser,
                "Application not in allowed list",
                "window"};
    }

    return {ActionVerdict::AllowLogged, "", "window"};
}

VerdictResult Governor::checkProcess(const ToolCall& call) const {
    if (!allowlist_->isCommandAllowed(call.target)) {
        return {ActionVerdict::DenyExplain,
                "Command not in allowed list",
                "process"};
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
        tool_name == "kb_status") {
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
        tool_name == "get_ui_tree") {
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
