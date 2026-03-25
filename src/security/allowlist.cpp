#include "security/allowlist.h"

#include <algorithm>

namespace wizard::security {

namespace {

bool containsIgnoreCase(std::string_view haystack, std::string_view needle) {
    if (needle.size() > haystack.size()) return false;
    auto it = std::search(
        haystack.begin(), haystack.end(),
        needle.begin(), needle.end(),
        [](char a, char b) { return std::tolower(a) == std::tolower(b); }
    );
    return it != haystack.end();
}

} // anonymous namespace

void Allowlist::addWorkspace(const std::filesystem::path& path) {
    workspaces_.push_back(std::filesystem::weakly_canonical(path));
}

void Allowlist::addAllowedApp(const std::string& app_name) {
    allowed_apps_.push_back(app_name);
}

void Allowlist::addAllowedDomain(const std::string& domain) {
    allowed_domains_.push_back(domain);
}

void Allowlist::addAllowedCommand(const std::string& command) {
    allowed_commands_.push_back(command);
}

void Allowlist::addAllowedFileExtension(const std::string& ext) {
    allowed_extensions_.push_back(ext);
}

bool Allowlist::isPathAllowed(const std::filesystem::path& path) const {
    auto canonical = std::filesystem::weakly_canonical(path);
    auto path_str = canonical.string();

    for (const auto& ws : workspaces_) {
        auto ws_str = ws.string();
        // Check if path starts with workspace
        if (path_str.size() >= ws_str.size() &&
            std::equal(ws_str.begin(), ws_str.end(), path_str.begin(),
                       [](char a, char b) { return std::tolower(a) == std::tolower(b); })) {
            return true;
        }
    }
    return false;
}

bool Allowlist::isAppAllowed(std::string_view app_name) const {
    for (const auto& app : allowed_apps_) {
        if (containsIgnoreCase(app_name, app)) {
            return true;
        }
    }
    return false;
}

bool Allowlist::isDomainAllowed(std::string_view domain) const {
    for (const auto& d : allowed_domains_) {
        if (containsIgnoreCase(domain, d)) {
            return true;
        }
    }
    return false;
}

bool Allowlist::isCommandAllowed(std::string_view command) const {
    // Extract just the command name (no path, no args)
    auto last_sep = command.find_last_of("/\\");
    auto cmd_name = (last_sep != std::string_view::npos)
                    ? command.substr(last_sep + 1)
                    : command;

    // Strip .exe suffix on Windows
    if (cmd_name.size() > 4) {
        auto suffix = cmd_name.substr(cmd_name.size() - 4);
        if (containsIgnoreCase(suffix, ".exe")) {
            cmd_name = cmd_name.substr(0, cmd_name.size() - 4);
        }
    }

    for (const auto& c : allowed_commands_) {
        if (containsIgnoreCase(cmd_name, c)) {
            return true;
        }
    }
    return false;
}

bool Allowlist::isFileExtensionAllowed(std::string_view ext) const {
    // Check custom extensions first
    for (const auto& e : allowed_extensions_) {
        if (containsIgnoreCase(ext, e)) {
            return true;
        }
    }

    // Then check default code extensions
    for (const auto& e : defaultCodeExtensions()) {
        if (containsIgnoreCase(ext, e)) {
            return true;
        }
    }

    return false;
}

const std::vector<std::string>& Allowlist::defaultCodeExtensions() {
    static const std::vector<std::string> exts = {
        ".py", ".ts", ".tsx", ".js", ".jsx", ".cpp", ".cxx", ".cc", ".c",
        ".h", ".hpp", ".hxx", ".java", ".kt", ".kts", ".swift", ".rs",
        ".go", ".cs", ".html", ".css", ".scss", ".less", ".json", ".yaml",
        ".yml", ".toml", ".md", ".txt", ".xml", ".gradle", ".cmake",
        ".sh", ".bash", ".bat", ".ps1", ".lua", ".rb", ".php", ".sql",
        ".proto", ".graphql", ".vue", ".svelte", ".dart", ".r", ".m",
        ".mm", ".zig", ".nim", ".v", ".d", ".asm", ".s",
        ".dockerfile", ".makefile", ".gitignore", ".editorconfig",
        ".env.example", ".ini", ".cfg", ".conf"
    };
    return exts;
}

} // namespace wizard::security
