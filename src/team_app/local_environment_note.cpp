#include "local_environment_note.h"

#include "team_types.h"

#include <algorithm>
#include <cctype>
#include <fstream>
#include <sstream>
#include <vector>

namespace {

std::string readSmallTextFile(const std::filesystem::path& path,
                              std::size_t max_bytes = 4096) {
    std::ifstream input(path, std::ios::binary);
    if (!input.good()) {
        return {};
    }
    std::string text;
    text.resize(max_bytes);
    input.read(text.data(), static_cast<std::streamsize>(max_bytes));
    text.resize(static_cast<std::size_t>(input.gcount()));
    return text;
}

bool buildTreeLooksWindowsGenerated(const std::filesystem::path& build_dir) {
    const std::string text =
        readSmallTextFile(build_dir / "wizard_tests[1]_include.cmake");
    if (text.empty()) {
        return false;
    }
    return text.find("C:/") != std::string::npos ||
           text.find("C:\\") != std::string::npos ||
           text.find("\\\\?\\") != std::string::npos;
}

bool looksLikeGitObjectId(const std::string& value) {
    const std::string trimmed = team_app::trimCopy(value);
    if (trimmed.size() != 40 && trimmed.size() != 64) {
        return false;
    }
    return std::all_of(trimmed.begin(), trimmed.end(), [](unsigned char ch) {
        return std::isxdigit(ch) != 0;
    });
}

std::filesystem::path resolveGitDir(const std::filesystem::path& repo_root) {
    std::error_code ec;
    const std::filesystem::path dot_git = repo_root / ".git";
    if (std::filesystem::is_directory(dot_git, ec)) {
        return dot_git;
    }
    if (!std::filesystem::is_regular_file(dot_git, ec)) {
        return {};
    }

    const std::string marker = team_app::trimCopy(readSmallTextFile(dot_git, 1024));
    constexpr std::string_view prefix = "gitdir:";
    if (!team_app::startsWith(team_app::toLowerCopy(marker), std::string(prefix))) {
        return {};
    }

    std::filesystem::path git_dir = team_app::trimCopy(marker.substr(prefix.size()));
    if (git_dir.is_relative()) {
        git_dir = repo_root / git_dir;
    }
    return git_dir.lexically_normal();
}

bool packedRefsContains(const std::filesystem::path& git_dir,
                        const std::string& ref_name) {
    std::ifstream input(git_dir / "packed-refs");
    if (!input.good()) {
        return false;
    }

    std::string line;
    while (std::getline(input, line)) {
        if (line.empty() || line[0] == '#' || line[0] == '^') {
            continue;
        }
        const std::string trimmed = team_app::trimCopy(line);
        const std::size_t separator = trimmed.find(' ');
        if (separator == std::string::npos) {
            continue;
        }
        if (trimmed.substr(separator + 1) != ref_name) {
            continue;
        }
        if (looksLikeGitObjectId(trimmed.substr(0, separator))) {
            return true;
        }
    }
    return false;
}

bool gitHeadHasCommit(const std::filesystem::path& git_dir) {
    const std::string head = team_app::trimCopy(readSmallTextFile(git_dir / "HEAD", 1024));
    if (head.empty()) {
        return false;
    }
    if (!team_app::startsWith(head, "ref:")) {
        return looksLikeGitObjectId(head);
    }

    const std::string ref_name = team_app::trimCopy(head.substr(4));
    if (ref_name.empty()) {
        return false;
    }

    const std::string loose_ref =
        team_app::trimCopy(readSmallTextFile(git_dir / std::filesystem::path(ref_name), 256));
    if (looksLikeGitObjectId(loose_ref)) {
        return true;
    }
    return packedRefsContains(git_dir, ref_name);
}

std::vector<std::string> contractGateFiles(const std::filesystem::path& repo_root) {
    std::vector<std::string> names;
    std::error_code ec;
    for (const auto& entry : std::filesystem::directory_iterator(repo_root, ec)) {
        if (ec) {
            break;
        }
        if (!entry.is_regular_file(ec) || ec) {
            continue;
        }
        const std::string name = entry.path().filename().string();
        if (!team_app::startsWith(name, "GATE_")) {
            continue;
        }
        constexpr std::string_view suffix = "_CONTRACT_SHA";
        if (name.size() <= suffix.size() ||
            name.compare(name.size() - suffix.size(), suffix.size(), suffix) != 0) {
            continue;
        }
        names.push_back(name);
    }
    std::sort(names.begin(), names.end());
    return names;
}

std::string joinNames(const std::vector<std::string>& names) {
    std::ostringstream out;
    for (std::size_t i = 0; i < names.size(); ++i) {
        if (i != 0) {
            out << ", ";
        }
        out << names[i];
    }
    return out.str();
}

} // namespace

namespace team_app {

std::string detectLocalEnvironmentNote(const std::filesystem::path& repo_root) {
    if (repo_root.empty()) {
        return {};
    }

    const bool has_build_host = std::filesystem::exists(repo_root / "build-host");
    const bool has_build_mac = std::filesystem::exists(repo_root / "build-mac");
    const bool stale_build = buildTreeLooksWindowsGenerated(repo_root / "build");

    std::vector<std::string> notes;
    if (has_build_host && has_build_mac) {
        notes.push_back(
            "Use `build-host` for shared C++ build/test verification and `build-mac` for the mac app on this checkout.");
    } else if (has_build_host) {
        notes.push_back("Use `build-host` for shared C++ build/test verification on this checkout.");
    } else if (has_build_mac) {
        notes.push_back("Use `build-mac` for the mac app build on this checkout.");
    }
    if (stale_build) {
        notes.push_back("`build/` appears to be a stale Windows-generated tree here. Do not rely on it unless you verify it first.");
    }

    const std::filesystem::path git_dir = resolveGitDir(repo_root);
    if (!git_dir.empty() && !gitHeadHasCommit(git_dir)) {
        notes.push_back(
            "Project preflight: this repository has no initial git commit yet (`HEAD` is unborn). Do not rely on `git diff HEAD`, branch anchoring, or commit-pinned review gates until the repo is bootstrapped.");
        const std::vector<std::string> gate_files = contractGateFiles(repo_root);
        if (!gate_files.empty()) {
            notes.push_back(
                "Project preflight: " + joinNames(gate_files) +
                " cannot be treated as branchable git gates yet. Treat them as contract markers unless you first create an initial commit and repin them to real commit SHAs.");
        }
    }

    if (notes.empty()) {
        return {};
    }

    std::ostringstream out;
    for (std::size_t i = 0; i < notes.size(); ++i) {
        if (i != 0) {
            out << ' ';
        }
        out << notes[i];
    }
    return out.str();
}

} // namespace team_app
