#include "launch_profile_utils.h"

#include "platform_utils.h"
#include "team_types.h"

#include <array>
#include <cstdlib>

namespace team_app {

std::string launchPresetNamePortable(LaunchPreset preset) {
    switch (preset) {
    case LaunchPreset::Codex:
        return "codex";
    case LaunchPreset::ClaudeLegacy:
        return "claude-legacy";
    case LaunchPreset::CustomLegacy:
        return "custom-legacy";
    case LaunchPreset::Gemini:
        return "gemini";
    case LaunchPreset::ClaudeCode:
    default:
        return "claude-code";
    }
}

LaunchPreset launchPresetFromNamePortable(std::string value) {
    value = toLowerCopy(trimCopy(std::move(value)));
    if (value == "codex") {
        return LaunchPreset::Codex;
    }
    if (value == "claude" || value == "claude-legacy") {
        return LaunchPreset::ClaudeLegacy;
    }
    if (value == "custom" || value == "custom-legacy") {
        return LaunchPreset::CustomLegacy;
    }
    if (value == "gemini") {
        return LaunchPreset::Gemini;
    }
    return LaunchPreset::ClaudeCode;
}

std::string sessionBackendNamePortable(SessionBackend backend) {
    switch (backend) {
    case SessionBackend::StreamJson:
        return "stream_json";
    case SessionBackend::LegacyPipe:
        return "legacy";
    case SessionBackend::ConPty:
    default:
        return "pty";
    }
}

SessionBackend sessionBackendFromNamePortable(std::string value) {
    value = toLowerCopy(trimCopy(std::move(value)));
    if (value == "stream_json") {
        return SessionBackend::StreamJson;
    }
    if (value == "legacy") {
        return SessionBackend::LegacyPipe;
    }
    return SessionBackend::ConPty;
}

nlohmann::json serializeLaunchProfile(const LaunchProfile& profile) {
    return nlohmann::json{
        {"preset", launchPresetNamePortable(profile.preset)},
        {"use_default", profile.use_default},
        {"follow_default_launcher", profile.follow_default_launcher},
        {"command", profile.command},
        {"args", profile.args},
        {"model", profile.model},
        {"cwd", profile.cwd},
        {"dangerous_mode", profile.dangerous_mode},
        {"interactive_backend", sessionBackendNamePortable(profile.interactive_backend)},
    };
}

LaunchProfile deserializeLaunchProfile(const nlohmann::json& payload) {
    LaunchProfile profile;
    profile.preset =
        launchPresetFromNamePortable(payload.value("preset", launchPresetNamePortable(profile.preset)));
    profile.use_default = payload.value("use_default", profile.use_default);
    profile.follow_default_launcher =
        payload.value("follow_default_launcher", profile.follow_default_launcher);
    profile.command = payload.value("command", std::string{});
    profile.args = payload.value("args", std::string{});
    profile.model = payload.value("model", std::string{});
    profile.cwd = payload.value("cwd", std::string{});
    profile.dangerous_mode = payload.value("dangerous_mode", profile.dangerous_mode);
    profile.interactive_backend = sessionBackendFromNamePortable(
        payload.value("interactive_backend", sessionBackendNamePortable(profile.interactive_backend)));
    return profile;
}

namespace {

std::string envOverridePath(const char* name) {
    if (const char* value = std::getenv(name)) {
        std::string trimmed = trimCopy(std::string(value));
        if (!trimmed.empty()) {
            return trimmed;
        }
    }
    return {};
}

std::string searchVsCodeWrapper(const char* extension_prefix, const char* relative_binary) {
    if (std::filesystem::path home = homeDirectoryPortable(); !home.empty()) {
        const std::filesystem::path root = home / ".vscode" / "extensions";
        std::error_code ec;
        if (!std::filesystem::exists(root, ec) || ec) {
            return {};
        }
        std::filesystem::path best;
        std::filesystem::file_time_type best_time{};
        for (const auto& entry : std::filesystem::directory_iterator(root, ec)) {
            if (ec || !entry.is_directory()) {
                continue;
            }
            const std::string name = entry.path().filename().string();
            if (name.rfind(extension_prefix, 0) != 0) {
                continue;
            }
            const std::filesystem::path candidate = entry.path() / relative_binary;
            if (!std::filesystem::exists(candidate, ec) || ec) {
                continue;
            }
            const auto modified = std::filesystem::last_write_time(candidate, ec);
            if (!best.empty() && !ec && modified <= best_time) {
                continue;
            }
            best = candidate;
            best_time = ec ? std::filesystem::file_time_type::min() : modified;
            ec.clear();
        }
        if (!best.empty()) {
            return best.string();
        }
    }
    return {};
}

std::string resolveCodexCliPathImpl() {
    if (std::string override_path = envOverridePath("WIZARD_CODEX_CLI"); !override_path.empty()) {
        return override_path;
    }
#ifdef _WIN32
    constexpr std::array<const char*, 2> kNames = {"codex.exe", "codex.cmd"};
#else
    constexpr std::array<const char*, 1> kNames = {"codex"};
#endif
    if (std::string path = searchPathForExecutablePortable({kNames.begin(), kNames.end()});
        !path.empty()) {
        return path;
    }
    if (std::string vscode = searchVsCodeWrapper("openai.chatgpt-", "bin/codex"); !vscode.empty()) {
        return vscode;
    }
#ifdef _WIN32
    if (std::filesystem::path home = homeDirectoryPortable(); !home.empty()) {
        const std::filesystem::path dotnet = home / ".dotnet" / "tools" / "codex.cmd";
        if (std::filesystem::exists(dotnet)) {
            return dotnet.string();
        }
    }
#endif
    return {};
}

std::string resolveClaudeCliPathImpl() {
    if (std::string override_path = envOverridePath("WIZARD_CLAUDE_CLI"); !override_path.empty()) {
        return override_path;
    }
#ifdef _WIN32
    constexpr std::array<const char*, 2> kNames = {"claude.exe", "claude.cmd"};
#else
    constexpr std::array<const char*, 1> kNames = {"claude"};
#endif
    if (std::string path = searchPathForExecutablePortable({kNames.begin(), kNames.end()});
        !path.empty()) {
        return path;
    }
    if (std::string vscode = searchVsCodeWrapper("anthropic.claude-code-", "bin/claude"); !vscode.empty()) {
        return vscode;
    }
    return {};
}

} // namespace

std::string resolveCodexCliPathPortable() {
    static const std::string cached = resolveCodexCliPathImpl();
    return cached;
}

std::string resolveClaudeCliPathPortable() {
    static const std::string cached = resolveClaudeCliPathImpl();
    return cached;
}

bool codexCliAvailablePortable() {
    return !resolveCodexCliPathPortable().empty();
}

bool claudeCliAvailablePortable() {
    return !resolveClaudeCliPathPortable().empty();
}

std::string resolvedLaunchCommandPreviewPortable(const LaunchProfile& profile) {
    if (!profile.command.empty()) {
        return profile.command;
    }
    switch (profile.preset) {
    case LaunchPreset::ClaudeCode:
        return resolveClaudeCliPathPortable().empty() ? "claude" : resolveClaudeCliPathPortable();
    case LaunchPreset::Codex:
        return resolveCodexCliPathPortable().empty() ? "codex" : resolveCodexCliPathPortable();
    case LaunchPreset::ClaudeLegacy:
        return "claude";
    case LaunchPreset::CustomLegacy:
#ifdef _WIN32
        return "cmd.exe";
#else
        return "/bin/sh";
#endif
    case LaunchPreset::Gemini:
        return "gemini";
    }
    return {};
}

} // namespace team_app
