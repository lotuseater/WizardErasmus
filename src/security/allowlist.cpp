#include "security/allowlist.h"

#include <algorithm>
#include <cctype>
#include <string>

namespace wizard::security {

namespace {

std::string toLower(std::string_view value) {
    std::string lowered;
    lowered.reserve(value.size());
    for (unsigned char c : value) {
        lowered.push_back(static_cast<char>(std::tolower(c)));
    }
    return lowered;
}

bool containsIgnoreCase(std::string_view haystack, std::string_view needle) {
    if (needle.size() > haystack.size()) return false;
    auto it = std::search(
        haystack.begin(), haystack.end(),
        needle.begin(), needle.end(),
        [](unsigned char a, unsigned char b) { return std::tolower(a) == std::tolower(b); }
    );
    return it != haystack.end();
}

std::string normalizeCommandName(std::string_view command) {
    auto last_sep = command.find_last_of("/\\");
    auto cmd_name = (last_sep != std::string_view::npos)
                    ? command.substr(last_sep + 1)
                    : command;

    auto lowered = toLower(cmd_name);
    for (std::string_view suffix : {".exe", ".cmd", ".bat", ".com", ".ps1"}) {
        if (lowered.size() > suffix.size() &&
            lowered.ends_with(suffix)) {
            lowered.resize(lowered.size() - suffix.size());
            break;
        }
    }
    return lowered;
}

bool isPathWithinWorkspace(const std::filesystem::path& candidate,
                           const std::filesystem::path& workspace) {
    auto ws_it = workspace.begin();
    auto ws_end = workspace.end();
    auto path_it = candidate.begin();
    auto path_end = candidate.end();

    for (; ws_it != ws_end; ++ws_it, ++path_it) {
        if (path_it == path_end) return false;
        if (toLower(ws_it->string()) != toLower(path_it->string())) {
            return false;
        }
    }

    return true;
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

    for (const auto& ws : workspaces_) {
        if (isPathWithinWorkspace(canonical, ws)) {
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
    auto normalized = toLower(domain);
    while (!normalized.empty() && normalized.back() == '.') {
        normalized.pop_back();
    }

    for (const auto& d : allowed_domains_) {
        auto allowed = toLower(d);
        while (!allowed.empty() && allowed.back() == '.') {
            allowed.pop_back();
        }
        if (normalized == allowed) {
            return true;
        }
        if (normalized.size() > allowed.size() &&
            normalized.ends_with(allowed) &&
            normalized[normalized.size() - allowed.size() - 1] == '.') {
            return true;
        }
    }
    return false;
}

bool Allowlist::isCommandAllowed(std::string_view command) const {
    auto normalized = normalizeCommandName(command);

    for (const auto& c : allowed_commands_) {
        if (normalized == normalizeCommandName(c)) {
            return true;
        }
    }
    return false;
}

bool Allowlist::isFileExtensionAllowed(std::string_view ext) const {
    auto normalized = toLower(ext);

    // Check custom extensions first
    for (const auto& e : allowed_extensions_) {
        if (normalized == toLower(e)) {
            return true;
        }
    }

    // Then check default code extensions
    for (const auto& e : defaultCodeExtensions()) {
        if (normalized == toLower(e)) {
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
