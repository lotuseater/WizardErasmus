#include "launch_profile_utils.h"

#include "platform_utils.h"
#include "team_types.h"
#include "win_cmdline.h"

#include <algorithm>
#include <array>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <optional>
#include <span>
#include <string_view>
#include <vector>

namespace team_app {

namespace {

bool isClaudeFamilyPresetPortable(LaunchPreset preset) {
    return preset == LaunchPreset::ClaudeCode || preset == LaunchPreset::ClaudeLegacy;
}

bool isClaudeModelAliasPortable(std::string_view value) {
    return value == "best" || value == "default" || value == "opus" ||
        value == "sonnet" || value == "haiku" || value == "opusplan";
}

bool isClaudeModelPortable(std::string_view value) {
    return isClaudeModelAliasPortable(value) ||
        value.starts_with("claude-") ||
        value.find("opus") != std::string_view::npos ||
        value.find("sonnet") != std::string_view::npos ||
        value.find("haiku") != std::string_view::npos;
}

bool isCodexModelPortable(std::string_view value) {
    return value.starts_with("gpt-") ||
        value.find("codex") != std::string_view::npos ||
        value.starts_with("o1") ||
        value.starts_with("o3") ||
        value.starts_with("o4");
}

bool isKnownCodexSystemWrapperPathPortable(const std::string& path) {
#ifdef _WIN32
    const std::string normalized =
        toLowerCopy(std::filesystem::path(path).lexically_normal().string());
    return normalized.find("\\.codex\\system-wrapper\\codex.cmd") != std::string::npos ||
           normalized.find("/.codex/system-wrapper/codex.cmd") != std::string::npos;
#else
    (void)path;
    return false;
#endif
}

std::vector<std::filesystem::path> wizardPwshCandidatePathsPortable() {
    std::vector<std::filesystem::path> candidates;
    if (const char* explicit_pwsh = std::getenv("WIZARD_PWSH_EXE")) {
        const std::string value = trimCopy(std::string(explicit_pwsh));
        if (!value.empty()) {
            candidates.emplace_back(std::filesystem::u8path(value));
            return candidates;
        }
    }
    if (const char* userprofile = std::getenv("USERPROFILE")) {
        const std::filesystem::path home = std::filesystem::u8path(userprofile);
        candidates.push_back(home / "Documents" / "GitHub" / "PowerShell" /
                             "src" / "powershell-win-core" / "bin" / "Release" /
                             "net11.0" / "win7-x64" / "publish" / "pwsh.exe");
        candidates.push_back(home / "Documents" / "GitHub" / "PowerShell" /
                             "src" / "powershell-win-core" / "bin" / "Debug" /
                             "net11.0" / "win7-x64" / "publish" / "pwsh.exe");
        candidates.push_back(home / "Documents" / "GitHub" / "PowerShell" /
                             "bin" / "pwsh.exe");
        candidates.push_back(home / "bin" / "pwsh.exe");
    }
    return candidates;
}

bool wizardPwshHasManagedTerminalFeaturesPortable(const std::filesystem::path& pwsh_exe) {
    try {
        const std::filesystem::path module_script =
            pwsh_exe.parent_path() / "Modules" / "Microsoft.PowerShell.Wizard" /
            "Start-WizardManagedTerminal.ps1";
        std::error_code ec;
        if (!std::filesystem::is_regular_file(module_script, ec)) {
            return false;
        }
        const std::string text = [&]() {
            std::ifstream input(module_script, std::ios::binary);
            if (!input) {
                return std::string{};
            }
            return std::string(std::istreambuf_iterator<char>(input),
                               std::istreambuf_iterator<char>());
        }();
        return text.find("WtTabColor") != std::string::npos &&
            text.find("PSModuleAnalysisCachePath") != std::string::npos &&
            text.find("--tabColor") != std::string::npos &&
            text.find("CommandScript") != std::string::npos &&
            text.find("teamapp") != std::string::npos &&
            text.find("ShellPid") != std::string::npos;
    } catch (...) {
        return false;
    }
}

std::string jsonStringOrCommandArgs(const nlohmann::json& payload, const char* key) {
    auto it = payload.find(key);
    if (it == payload.end()) {
        return {};
    }
    if (it->is_string()) {
        return trimCopy(it->get<std::string>());
    }
    if (!it->is_array()) {
        return {};
    }
    std::vector<std::string> parts;
    parts.reserve(it->size());
    for (const auto& item : *it) {
        if (!item.is_string()) {
            continue;
        }
        const std::string value = trimCopy(item.get<std::string>());
        if (!value.empty()) {
            parts.push_back(value);
        }
    }
    return joinWindowsCommandArgsForCreateProcess(parts);
}

std::string normalizeModelForPresetPortable(std::string model, LaunchPreset preset) {
    model = trimCopy(std::move(model));
    if (model.empty()) {
        return {};
    }

    const std::string lower = toLowerCopy(model);
    if (preset == LaunchPreset::Codex) {
        return isClaudeModelPortable(lower) ? std::string{} : model;
    }
    if (isClaudeFamilyPresetPortable(preset)) {
        return isCodexModelPortable(lower) ? std::string{} : model;
    }
    return model;
}

std::string normalizeReasoningEffortForPresetPortable(std::string effort, LaunchPreset preset) {
    effort = toLowerCopy(trimCopy(std::move(effort)));
    if (effort.empty()) {
        return {};
    }

    if (preset == LaunchPreset::Codex) {
        if (effort == "max") {
            return "xhigh";
        }
        if (effort == "low" || effort == "medium" || effort == "high" || effort == "xhigh") {
            return effort;
        }
        return {};
    }

    if (isClaudeFamilyPresetPortable(preset)) {
        if (effort == "xhigh") {
            return "max";
        }
        if (effort == "low" || effort == "medium" || effort == "high" ||
            effort == "max" || effort == "auto") {
            return effort;
        }
        return {};
    }

    return effort;
}

} // namespace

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
        return "claude-code";
    default:
        return "gemini";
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

std::string wizardBridgeModeNamePortable(WizardBridgeMode mode) {
    switch (mode) {
    case WizardBridgeMode::Broad:
        return "broad";
    case WizardBridgeMode::SafeFiltered:
    default:
        return "safe_filtered";
    }
}

WizardBridgeMode wizardBridgeModeFromNamePortable(std::string value) {
    value = toLowerCopy(trimCopy(std::move(value)));
    if (value == "broad") {
        return WizardBridgeMode::Broad;
    }
    return WizardBridgeMode::SafeFiltered;
}

nlohmann::json serializeLaunchProfile(const LaunchProfile& profile) {
    const LaunchProfile normalized = normalizeLaunchProfileDefaultsPortable(profile);
    return nlohmann::json{
        {"preset", launchPresetNamePortable(normalized.preset)},
        {"use_default", normalized.use_default},
        {"follow_default_launcher", normalized.follow_default_launcher},
        {"user_explicit", normalized.user_explicit},
        {"command", normalized.command},
        {"args", normalized.args},
        {"model", normalized.model},
        {"reasoning_effort", normalized.reasoning_effort},
        {"cwd", normalized.cwd},
        {"dangerous_mode", normalized.dangerous_mode},
        {"interactive_backend", sessionBackendNamePortable(normalized.interactive_backend)},
        {"wizard_bridge_mode", wizardBridgeModeNamePortable(normalized.wizard_bridge_mode)},
    };
}

LaunchProfile deserializeLaunchProfile(const nlohmann::json& payload) {
    LaunchProfile profile;
    profile.preset =
        launchPresetFromNamePortable(payload.value("preset", launchPresetNamePortable(profile.preset)));
    profile.use_default = payload.value("use_default", profile.use_default);
    profile.follow_default_launcher =
        payload.value("follow_default_launcher", profile.follow_default_launcher);
    profile.user_explicit = payload.value("user_explicit", profile.user_explicit);
    profile.command = jsonStringOrCommandArgs(payload, "command");
    profile.args = jsonStringOrCommandArgs(payload, "args");
    profile.model = jsonStringOrCommandArgs(payload, "model");
    profile.reasoning_effort = jsonStringOrCommandArgs(payload, "reasoning_effort");
    profile.cwd = jsonStringOrCommandArgs(payload, "cwd");
    profile.dangerous_mode = payload.value("dangerous_mode", profile.dangerous_mode);
    profile.interactive_backend = sessionBackendFromNamePortable(
        payload.value("interactive_backend", sessionBackendNamePortable(profile.interactive_backend)));
    profile.wizard_bridge_mode = wizardBridgeModeFromNamePortable(
        payload.value("wizard_bridge_mode", wizardBridgeModeNamePortable(profile.wizard_bridge_mode)));
    return normalizeLaunchProfileDefaultsPortable(profile);
}

std::string defaultModelForPresetPortable(LaunchPreset preset) {
    switch (preset) {
    case LaunchPreset::Codex:
        return "gpt-5.5";
    case LaunchPreset::ClaudeCode:
    case LaunchPreset::ClaudeLegacy:
        return "best";
    case LaunchPreset::CustomLegacy:
        return {};
    case LaunchPreset::Gemini:
        return "flash";
    default:
        return {};
    }
}

std::string defaultReasoningEffortForPresetPortable(LaunchPreset preset) {
    switch (preset) {
    case LaunchPreset::Codex:
        return "xhigh";
    case LaunchPreset::ClaudeCode:
    case LaunchPreset::ClaudeLegacy:
        return "max";
    case LaunchPreset::CustomLegacy:
    case LaunchPreset::Gemini:
    default:
        return {};
    }
}

SessionBackend defaultSessionBackendForPresetPortable(LaunchPreset preset) {
    switch (preset) {
    case LaunchPreset::Codex:
        return SessionBackend::ConPty;
    case LaunchPreset::ClaudeCode:
        return SessionBackend::StreamJson;
    case LaunchPreset::ClaudeLegacy:
    case LaunchPreset::CustomLegacy:
    case LaunchPreset::Gemini:
    default:
        return SessionBackend::LegacyPipe;
    }
}

LaunchPreset inferredPresetForModelOverridePortable(std::string_view model,
                                                    LaunchPreset fallback_preset) {
    const std::string trimmed = toLowerCopy(trimCopy(std::string(model)));
    if (trimmed.empty()) {
        return fallback_preset;
    }
    if (isCodexModelPortable(trimmed)) {
        return LaunchPreset::Codex;
    }
    if (isClaudeModelPortable(trimmed)) {
        if (fallback_preset == LaunchPreset::ClaudeLegacy) {
            return LaunchPreset::ClaudeLegacy;
        }
        return LaunchPreset::ClaudeCode;
    }
    return fallback_preset;
}

LaunchProfile normalizeLaunchProfileDefaultsPortable(LaunchProfile profile) {
    if (const char* forced = std::getenv("WIZARD_TEAM_APP_FORCE_MODEL")) {
        std::string trimmed = trimCopy(std::string(forced));
        if (!trimmed.empty()) {
            profile.model = std::move(trimmed);
        }
    }
    if (const char* forced = std::getenv("WIZARD_TEAM_APP_FORCE_REASONING_EFFORT")) {
        std::string trimmed = trimCopy(std::string(forced));
        if (!trimmed.empty()) {
            profile.reasoning_effort = std::move(trimmed);
        }
    }
    profile.model = normalizeModelForPresetPortable(std::move(profile.model), profile.preset);
    if (profile.model.empty()) {
        profile.model = defaultModelForPresetPortable(profile.preset);
    }

    profile.reasoning_effort =
        normalizeReasoningEffortForPresetPortable(std::move(profile.reasoning_effort), profile.preset);
    if (profile.reasoning_effort.empty()) {
        profile.reasoning_effort = defaultReasoningEffortForPresetPortable(profile.preset);
    }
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

std::vector<std::filesystem::path> editorExtensionRoots() {
    std::vector<std::filesystem::path> roots;
    if (std::filesystem::path home = homeDirectoryPortable(); !home.empty()) {
        for (const char* relative_root : {".vscode/extensions", ".cursor/extensions",
                                          ".vscode-insiders/extensions"}) {
            const std::filesystem::path root = home / relative_root;
            if (std::find(roots.begin(), roots.end(), root) == roots.end()) {
                roots.push_back(root);
            }
        }
    }
    return roots;
}

std::string searchEditorExtensionBinary(const char* extension_prefix,
                                        std::span<const char* const> binary_names) {
    std::filesystem::path best;
    std::filesystem::file_time_type best_time{};
    bool found = false;
    for (const auto& root : editorExtensionRoots()) {
        std::error_code ec;
        if (!std::filesystem::exists(root, ec) || ec) {
            continue;
        }
        for (const auto& entry : std::filesystem::directory_iterator(root, ec)) {
            if (ec || !entry.is_directory()) {
                ec.clear();
                continue;
            }
            const std::string name = entry.path().filename().string();
            if (name.rfind(extension_prefix, 0) != 0) {
                continue;
            }
            for (const char* relative_root : {"bin", "resources/native-binary"}) {
                const std::filesystem::path scan_root = entry.path() / relative_root;
                if (!std::filesystem::exists(scan_root, ec) || ec) {
                    ec.clear();
                    continue;
                }
                for (const auto& bin_entry :
                     std::filesystem::recursive_directory_iterator(scan_root, ec)) {
                    if (ec || !bin_entry.is_regular_file()) {
                        ec.clear();
                        continue;
                    }
                    const std::string file_name = bin_entry.path().filename().string();
                    if (std::find(binary_names.begin(), binary_names.end(), file_name) ==
                        binary_names.end()) {
                        continue;
                    }
                    const auto modified = std::filesystem::last_write_time(bin_entry.path(), ec);
                    const auto candidate_time =
                        ec ? std::filesystem::file_time_type::min() : modified;
                    ec.clear();
                    if (!found || candidate_time > best_time) {
                        best = bin_entry.path();
                        best_time = candidate_time;
                        found = true;
                    }
                }
            }
        }
    }
    return found ? best.string() : std::string{};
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
    if (std::string path = searchPathForExecutablePortable(std::vector<std::string>{"codex.exe"});
        !path.empty()) {
        return path;
    }
#ifdef _WIN32
    const std::string path_wrapper =
        searchPathForExecutablePortable(std::vector<std::string>{"codex.cmd"});
    if (std::filesystem::path home = homeDirectoryPortable(); !home.empty()) {
        const std::filesystem::path dotnet = home / ".dotnet" / "tools" / "codex.cmd";
        const std::string vscode = searchEditorExtensionBinary("openai.chatgpt-", kNames);
        if (!vscode.empty()) {
            return vscode;
        }
        if (!path_wrapper.empty() &&
            !isKnownCodexSystemWrapperPathPortable(path_wrapper)) {
            return path_wrapper;
        }
        if (std::filesystem::exists(dotnet)) {
            return dotnet.string();
        }
    }
    if (!path_wrapper.empty()) {
        return path_wrapper;
    }
#else
    if (std::string vscode = searchEditorExtensionBinary("openai.chatgpt-", kNames);
        !vscode.empty()) {
        return vscode;
    }
    const std::vector<std::string> path_candidates(kNames.begin(), kNames.end());
    if (std::string path = searchPathForExecutablePortable(path_candidates);
        !path.empty()) {
        return path;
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
    const std::vector<std::string> path_candidates(kNames.begin(), kNames.end());
    if (std::string path = searchPathForExecutablePortable(path_candidates);
        !path.empty()) {
        return path;
    }
    if (std::string vscode = searchEditorExtensionBinary("anthropic.claude-code-", kNames);
        !vscode.empty()) {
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

std::string resolveWizardPwshExePortable() {
    if (const char* explicit_pwsh = std::getenv("WIZARD_PWSH_EXE")) {
        const std::string value = trimCopy(std::string(explicit_pwsh));
        if (!value.empty()) {
            return value;
        }
    }

    for (const auto& candidate : wizardPwshCandidatePathsPortable()) {
        std::error_code ec;
        if (std::filesystem::is_regular_file(candidate, ec) &&
            wizardPwshHasManagedTerminalFeaturesPortable(candidate)) {
            return candidate.string();
        }
    }

    if (const char* system_root = std::getenv("SystemRoot")) {
        std::filesystem::path candidate =
            std::filesystem::u8path(system_root) / "System32" / "WindowsPowerShell" /
            "v1.0" / "powershell.exe";
        std::error_code ec;
        if (std::filesystem::is_regular_file(candidate, ec)) {
            return candidate.string();
        }
    }
    return std::string("powershell.exe");
}

bool launchProfileSharesLauncherIdentityPortable(const LaunchProfile& a,
                                                 const LaunchProfile& b) {
    return a.preset == b.preset &&
        a.command == b.command &&
        a.args == b.args &&
        a.dangerous_mode == b.dangerous_mode &&
        a.interactive_backend == b.interactive_backend &&
        a.wizard_bridge_mode == b.wizard_bridge_mode;
}

bool shouldFollowDefaultLauncherHeuristicPortable(
    const std::string& agent_id,
    const LaunchProfile& override_profile,
    const LaunchProfile& reference_default) {
    const bool is_managed_role = isSubworkerId(agent_id) || isLeaderId(agent_id);
    return is_managed_role &&
        !override_profile.use_default &&
        !override_profile.follow_default_launcher &&
        launchProfileSharesLauncherIdentityPortable(override_profile, reference_default);
}

std::vector<std::string> clearStaleFailoverOverridesPortable(
    std::map<std::string, LaunchProfile>& overrides,
    const LaunchProfile& restored_default,
    const std::optional<std::vector<std::string>>& stale_failover_candidates) {
    std::vector<std::string> reset_ids;
    auto candidate_matches = [&](const std::string& agent_id) {
        if (!stale_failover_candidates.has_value()) {
            return true;
        }
        return std::find(stale_failover_candidates->begin(),
                         stale_failover_candidates->end(),
                         agent_id) != stale_failover_candidates->end();
    };
    for (auto it = overrides.begin(); it != overrides.end(); ) {
        const std::string& agent_id = it->first;
        const LaunchProfile& profile = it->second;
        const bool keep =
            profile.user_explicit ||
            profile.use_default ||
            !candidate_matches(agent_id) ||
            launchProfileSharesLauncherIdentityPortable(profile, restored_default) ||
            !(isPrimaryWorkerId(agent_id) || isSubworkerId(agent_id) ||
              isLeaderId(agent_id));
        if (keep) {
            ++it;
            continue;
        }
        // Drop the override entirely so the agent falls back to the default
        // profile (use_default=true behavior in profileForAgent).  Previously
        // we only flipped follow_default_launcher=true, which left a stale
        // codex preset/model in the saved state and confused later code paths.
        reset_ids.push_back(agent_id);
        it = overrides.erase(it);
    }
    return reset_ids;
}

} // namespace team_app
