#include "task_project_path.h"

#include "team_types.h"

#include <cctype>
#include <system_error>
#include <vector>

namespace {

std::optional<std::filesystem::path> extractWorkOnlyInPath(std::string_view task_text) {
    constexpr std::string_view marker = "Work only in:";
    const std::size_t pos = task_text.find(marker);
    if (pos == std::string_view::npos) {
        return std::nullopt;
    }
    const std::size_t begin = pos + marker.size();
    const std::size_t end = task_text.find_first_of("\r\n", begin);
    std::string value = team_app::trimCopy(std::string(
        task_text.substr(begin, end == std::string_view::npos ? std::string_view::npos : end - begin)));
    if (value.empty()) {
        return std::nullopt;
    }
    return std::filesystem::u8path(value).lexically_normal();
}

std::string normalizePath(std::string raw) {
    raw = team_app::trimCopy(raw);
    if (raw.empty()) {
        return {};
    }

    std::error_code ec;
    std::filesystem::path path = std::filesystem::path(raw).lexically_normal();
    if (std::filesystem::exists(path, ec)) {
        if (std::filesystem::is_regular_file(path, ec)) {
            path = path.parent_path();
        }
    } else if (path.has_extension()) {
        std::filesystem::path parent = path.parent_path();
        if (!parent.empty()) {
            path = parent;
        }
    }
    return path.string();
}

bool isPathBreak(char ch) {
    return ch == ' ' || ch == '"' || ch == '\'' || ch == '\r' || ch == '\n' ||
           ch == ',' || ch == ')' || ch == ']' || ch == '>' || ch == '|';
}

std::string trimPathPunctuation(std::string value) {
    while (!value.empty()) {
        const char ch = value.back();
        if (ch == '.' || ch == '!' || ch == ';' || ch == ':' || ch == '?') {
            value.pop_back();
            continue;
        }
        break;
    }
    return value;
}

std::vector<std::string> absolutePathCandidates(const std::string& text) {
    std::vector<std::string> candidates;
    for (std::size_t i = 0; i < text.size(); ++i) {
        bool starts_path = false;
        if (text[i] == '/') {
            // Only treat '/' as an absolute path start if it is at the
            // beginning of the text or preceded by a path-break character.
            // Otherwise it is a separator inside a relative path like
            // "src/team_app/..." and not an absolute root "/team_app/...".
            if (i == 0 || isPathBreak(text[i - 1])) {
                starts_path = true;
            }
        } else if (i + 2 < text.size() &&
                   std::isalpha(static_cast<unsigned char>(text[i])) &&
                   text[i + 1] == ':' &&
                   (text[i + 2] == '\\' || text[i + 2] == '/')) {
            starts_path = true;
        }
        if (!starts_path) {
            continue;
        }
        std::size_t end = i;
        while (end < text.size() && !isPathBreak(text[end])) {
            ++end;
        }
        std::string candidate = trimPathPunctuation(text.substr(i, end - i));
        candidate = normalizePath(candidate);
        if (!candidate.empty()) {
            candidates.push_back(candidate);
        }
        i = end;
    }
    return candidates;
}

std::string extractFolderNameAfterPhrase(const std::string& text,
                                         std::size_t search_start) {
    const std::string lower = team_app::toLowerCopy(text.substr(search_start));
    std::size_t phrase = lower.find("new folder");
    std::size_t phrase_len = std::string("new folder").size();
    if (phrase == std::string::npos) {
        phrase = lower.find("folder");
        phrase_len = std::string("folder").size();
    }
    if (phrase == std::string::npos) {
        return {};
    }
    std::size_t index = search_start + phrase + phrase_len;
    while (index < text.size() &&
           (text[index] == ' ' || text[index] == '\t' || text[index] == '"' ||
            text[index] == '\'' || text[index] == '-' || text[index] == ':')) {
        ++index;
    }
    std::size_t end = index;
    while (end < text.size()) {
        const unsigned char ch = static_cast<unsigned char>(text[end]);
        if (std::isalnum(ch) || text[end] == '_' || text[end] == '-' || text[end] == '.') {
            ++end;
            continue;
        }
        break;
    }
    return trimPathPunctuation(team_app::trimCopy(text.substr(index, end - index)));
}

std::string childCandidateIfAny(const std::filesystem::path& base,
                                const std::string& task_text,
                                std::size_t search_start) {
    const std::string folder = extractFolderNameAfterPhrase(task_text, search_start);
    if (folder.empty()) {
        return {};
    }
    std::error_code ec;
    const std::filesystem::path candidate = (base / folder).lexically_normal();
    if (std::filesystem::exists(candidate, ec) || std::filesystem::exists(candidate / ".git", ec)) {
        return candidate.string();
    }
    return {};
}

// Walk up from a directory to find the nearest git repository root.
// Returns the input path unchanged if no .git is found.
std::string gitRootOrSelf(const std::string& dir) {
    std::error_code ec;
    std::filesystem::path p = std::filesystem::absolute(dir, ec);
    if (ec) {
        return dir;
    }
    while (!p.empty() && p.has_parent_path()) {
        if (std::filesystem::exists(p / ".git", ec)) {
            return p.string();
        }
        auto parent = p.parent_path();
        if (parent == p) {
            break;
        }
        p = parent;
    }
    return dir;
}

} // namespace

namespace team_app {

std::string inferTaskProjectPath(const std::string& task_text,
                                 const std::filesystem::path& fallback) {
    if (auto work_only_in = extractWorkOnlyInPath(task_text)) {
        return normalizePath(work_only_in->string());
    }

    const std::vector<std::string> candidates = absolutePathCandidates(task_text);
    for (const auto& candidate_str : candidates) {
        const std::filesystem::path candidate(candidate_str);
        if (const std::string child = childCandidateIfAny(candidate, task_text, 0);
            !child.empty()) {
            return gitRootOrSelf(child);
        }
        if (!candidate_str.empty()) {
            return gitRootOrSelf(candidate_str);
        }
    }

    if (!fallback.empty()) {
        if (const std::string child = childCandidateIfAny(fallback, task_text, 0);
            !child.empty()) {
            return gitRootOrSelf(child);
        }
        return gitRootOrSelf(normalizePath(fallback.string()));
    }
    return {};
}

} // namespace team_app
