#include "app_window.h"

#include "agent_process.h"           // launchPresetName(), free fn
#include "launch_profile_utils.h"    // *Portable launch helpers, codexCliAvailablePortable, defaultSessionBackendForPresetPortable
#include "team_workflow_state.h"     // wf_->network_available
#include "resources.h"               // kDimText

#include <algorithm>
#include <cstdlib>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include <nlohmann/json.hpp>

#include <shellapi.h>   // CommandLineToArgvW
#include <windows.h>
#include <windowsx.h>   // ComboBox_GetCurSel, Button_GetCheck, BST_CHECKED

using namespace team_app;

namespace {

using json = nlohmann::json;
using team_app::trimCopy;
using team_app::toLowerCopy;
using team_app::startsWith;
using team_app::isEranaId;
using team_app::isSubworkerId;
using team_app::kEranaId;

// ---------------------------------------------------------------------------
// Helpers copied from app_window.cpp's anonymous namespace. Anonymous-namespace
// linkage is per-TU, so these duplicates do not cause ODR conflicts.
// Phase E1 follow-up: lift to a shared app_window_internal.h once all E1
// partials have landed.
// ---------------------------------------------------------------------------

std::wstring utf8ToWideLocal(const std::string& text) {
    if (text.empty()) {
        return {};
    }
    int len = MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, nullptr, 0);
    if (len <= 0) {
        return {};
    }
    std::wstring buffer(static_cast<size_t>(len), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len);
    buffer.resize(static_cast<size_t>(std::max(len - 1, 0)));
    return buffer;
}

std::wstring controlText(HWND hwnd) {
    int len = GetWindowTextLengthW(hwnd);
    if (len <= 0) {
        return {};
    }
    std::wstring text(static_cast<size_t>(len + 1), L'\0');
    int written = GetWindowTextW(hwnd, text.data(), len + 1);
    text.resize(static_cast<size_t>(std::max(written, 0)));
    return text;
}

std::vector<std::wstring> splitCommandLineWindows(const std::wstring& raw) {
    std::wstring trimmed = trimCopy(raw);
    if (trimmed.empty()) {
        return {};
    }
    int argc = 0;
    LPWSTR* argv = CommandLineToArgvW(trimmed.c_str(), &argc);
    if (!argv) {
        return { trimmed };
    }

    std::vector<std::wstring> parts;
    parts.reserve(static_cast<size_t>(argc));
    for (int i = 0; i < argc; ++i) {
        parts.emplace_back(argv[i]);
    }
    LocalFree(argv);
    return parts;
}

std::wstring displayNameForAgentId(std::string_view agent_id) {
    if (agent_id == "erasmus") {
        return L"Erasmus";
    }
    if (agent_id == "fenrus") {
        return L"Fenrus";
    }
    if (agent_id == kEranaId) {
        return L"Erana";
    }
    if (agent_id.find("worker-") == 0) {
        size_t worker_num_pos = std::string_view("worker-").size();
        size_t subworker_pos = agent_id.find("-subworker-");
        if (subworker_pos == std::string_view::npos) {
            return L"Worker " + utf8ToWideLocal(std::string(agent_id.substr(worker_num_pos)));
        }
        std::wstring worker_num = utf8ToWideLocal(std::string(agent_id.substr(worker_num_pos, subworker_pos - worker_num_pos)));
        std::wstring subworker_num = utf8ToWideLocal(std::string(agent_id.substr(subworker_pos + std::string_view("-subworker-").size())));
        return L"Subworker " + worker_num + L"." + subworker_num;
    }
    return utf8ToWideLocal(std::string(agent_id));
}

std::string sessionBackendName(SessionBackend backend) {
    switch (backend) {
    case SessionBackend::ConPty:
        return "pty";
    case SessionBackend::StreamJson:
        return "stream_json";
    case SessionBackend::LegacyPipe:
    default:
        return "legacy";
    }
}

LaunchProfile normalizeLaunchProfileForTeamApp(LaunchProfile profile) {
    return normalizeLaunchProfileDefaultsPortable(std::move(profile));
}

bool isExecPreset(LaunchPreset preset) {
    return preset == LaunchPreset::ClaudeCode || preset == LaunchPreset::Codex;
}

bool isClaudeFamilyPreset(LaunchPreset preset) {
    return preset == LaunchPreset::ClaudeCode || preset == LaunchPreset::ClaudeLegacy;
}

bool launchProfileSharesLauncherIdentity(const LaunchProfile& lhs, const LaunchProfile& rhs) {
    return team_app::launchProfileSharesLauncherIdentityPortable(lhs, rhs);
}

std::string normalizeModelForPreset(std::string model, LaunchPreset preset) {
    model = trimCopy(std::move(model));
    if (model.empty()) {
        return {};
    }

    const std::string lower = toLowerCopy(model);
    if (preset == LaunchPreset::Codex) {
        if (startsWith(lower, "claude-") || lower == "best" || lower == "default" ||
            lower == "opus" || lower == "sonnet" || lower == "haiku" ||
            lower.find("opus") != std::string::npos ||
            lower.find("sonnet") != std::string::npos ||
            lower.find("haiku") != std::string::npos) {
            return {};
        }
        return model;
    }

    if (isClaudeFamilyPreset(preset)) {
        if (startsWith(lower, "gpt-") ||
            lower.find("codex") != std::string::npos ||
            startsWith(lower, "o1") ||
            startsWith(lower, "o3") ||
            startsWith(lower, "o4")) {
            return {};
        }
    }
    return model;
}

bool shouldFollowDefaultLauncherHeuristic(const std::string& agent_id,
                                          const LaunchProfile& override,
                                          const LaunchProfile& reference_default) {
    return team_app::shouldFollowDefaultLauncherHeuristicPortable(
        agent_id, override, reference_default);
}

LaunchProfile mergedLaunchProfileWithDefaultLauncher(const LaunchProfile& shared_default,
                                                     const LaunchProfile& override) {
    LaunchProfile merged = shared_default;
    merged.use_default = false;
    merged.follow_default_launcher = true;
    merged.model = normalizeModelForPreset(override.model, merged.preset);
    if (!override.cwd.empty()) {
        merged.cwd = override.cwd;
    }
    return normalizeLaunchProfileForTeamApp(merged);
}

std::string eranaLaunchCommand() {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_GEMINI_COMMAND")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            return value;
        }
    }
#ifdef _WIN32
    return "gemini.cmd";
#else
    return "gemini";
#endif
}

std::string eranaLaunchArgs() {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_GEMINI_ARGS")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            return value;
        }
    }
    std::string args = "--approval-mode plan";
    if (const char* env = std::getenv("WIZARD_TEAM_APP_GEMINI_MODEL")) {
        std::string model = trimCopy(std::string(env));
        if (!model.empty()) {
            args += " --model " + model;
        }
    } else {
        args += " --model flash";
    }
    return args;
}

LaunchProfile eranaLaunchProfile() {
    LaunchProfile profile;
    profile.preset = LaunchPreset::CustomLegacy;
    profile.use_default = false;
    profile.command = eranaLaunchCommand();
    profile.args = eranaLaunchArgs();
    profile.dangerous_mode = false;
    profile.interactive_backend = SessionBackend::ConPty;
    return normalizeLaunchProfileForTeamApp(profile);
}

json launchProfileToJson(const LaunchProfile& profile) {
    LaunchProfile normalized = normalizeLaunchProfileForTeamApp(profile);
    return json{
        {"preset", launchPresetName(normalized.preset)},
        {"use_default", normalized.use_default},
        {"follow_default_launcher", normalized.follow_default_launcher},
        {"command", normalized.command},
        {"args", normalized.args},
        {"model", normalized.model},
        {"reasoning_effort", normalized.reasoning_effort},
        {"cwd", normalized.cwd},
        {"dangerous_mode", normalized.dangerous_mode},
        {"interactive_backend", sessionBackendName(normalized.interactive_backend)},
        {"wizard_bridge_mode", wizardBridgeModeNamePortable(normalized.wizard_bridge_mode)},
    };
}

std::optional<std::string> optionalJsonStringField(const json& payload,
                                                   std::initializer_list<const char*> keys) {
    for (const char* key : keys) {
        if (!payload.contains(key) || !payload[key].is_string()) {
            continue;
        }
        return trimCopy(payload[key].get<std::string>());
    }
    return std::nullopt;
}

bool parseTeamRunModeField(const json& payload,
                           team_app::TeamRunMode& mode,
                           std::string& error_message) {
    const std::optional<std::string> raw =
        optionalJsonStringField(payload, {"team_mode", "mode"});
    if (!raw.has_value()) {
        return false;
    }
    const std::string lower = toLowerCopy(*raw);
    if (lower == "agent") {
        mode = team_app::TeamRunMode::Agent;
        return true;
    }
    if (lower == "simple") {
        mode = team_app::TeamRunMode::Simple;
        return true;
    }
    if (lower == "full") {
        mode = team_app::TeamRunMode::Full;
        return true;
    }
    error_message = "team_mode must be agent, simple, or full";
    return false;
}

bool parseLaunchPresetField(const std::string& value,
                            LaunchPreset& preset,
                            std::string& error_message) {
    const std::string lower = toLowerCopy(trimCopy(value));
    if (lower == "claude-code" || lower == "claude" || lower == "claudecode") {
        preset = LaunchPreset::ClaudeCode;
        return true;
    }
    if (lower == "codex") {
        preset = LaunchPreset::Codex;
        return true;
    }
    if (lower == "claude-legacy" || lower == "claudelegacy") {
        preset = LaunchPreset::ClaudeLegacy;
        return true;
    }
    if (lower == "custom-legacy" || lower == "customlegacy" || lower == "custom") {
        preset = LaunchPreset::CustomLegacy;
        return true;
    }
    if (lower == "gemini") {
        preset = LaunchPreset::Gemini;
        return true;
    }
    error_message =
        "launcher preset must be one of claude-code, codex, claude-legacy, custom-legacy, or gemini";
    return false;
}

}  // namespace

// =============================================================================
// AppWindow profile / launcher methods (extracted from app_window.cpp 4797-5059)
// =============================================================================

LaunchProfile AppWindow::buildProfileFromToolbar(bool use_default) const {
    return buildProfileFromToolbarPreset(
        presetFromComboIndex(ComboBox_GetCurSel(launcher_combo_)),
        use_default);
}

std::string AppWindow::currentToolbarProfilePayload() const {
    const TeamRunMode run_mode =
        teamRunModeFromComboIndex(ComboBox_GetCurSel(team_mode_combo_));
    const LaunchProfile profile = buildProfileFromToolbar(false);
    const int fenrus_index = fenrus_combo_ ? ComboBox_GetCurSel(fenrus_combo_) : 0;
    const std::string fenrus_selection = fenrus_index <= 0
        ? std::string("default")
        : launchPresetName(presetFromComboIndex(fenrus_index - 1));
    return nlohmann::json{
        {"team_mode", team_app::teamRunModeWireValue(run_mode)},
        {"default_profile", launchProfileToJson(profile)},
        {"fenrus_launcher_selection", fenrus_selection},
        {"fenrus_launcher_follows_shared_profile", fenrus_index <= 0},
    }.dump();
}

LaunchProfile AppWindow::buildProfileFromToolbarPreset(LaunchPreset preset, bool use_default) const {
    LaunchProfile profile;
    profile.use_default = use_default;
    profile.preset = preset;
    // Codex uses ConPty (exec transport with per-prompt subprocesses).
    // ClaudeCode uses StreamJson (bidirectional JSON streaming: persistent process,
    // real-time output, session persistence).  Fallback: LegacyPipe for custom/Gemini.
    if (profile.preset == LaunchPreset::Codex) {
        profile.interactive_backend = SessionBackend::ConPty;
    } else if (profile.preset == LaunchPreset::ClaudeCode) {
        profile.interactive_backend = SessionBackend::StreamJson;
    } else {
        profile.interactive_backend = SessionBackend::LegacyPipe;
    }
    profile.dangerous_mode = Button_GetCheck(danger_check_) == BST_CHECKED;

    std::wstring raw_command = trimCopy(controlText(command_edit_));
    if (isExecPreset(profile.preset)) {
        profile.command = toUtf8(raw_command);
    } else {
        for (const auto& part : splitCommandLineWindows(raw_command)) {
            if (profile.command.empty()) {
                profile.command = toUtf8(part);
                continue;
            }
            if (!profile.args.empty()) {
                profile.args.push_back(' ');
            }
            profile.args += quoteCmdArg(toUtf8(part));
        }
    }

    if (profile.preset == LaunchPreset::CustomLegacy && profile.command.empty()) {
        profile.command = "cmd.exe";
    }
    return normalizeLaunchProfileForTeamApp(profile);
}

void AppWindow::setFenrusLauncherSelection(std::optional<LaunchPreset> preset,
                                           bool sync_with_shared_profile,
                                           bool announce) {
    bool changed = fenrus_launcher_override_ != preset ||
                   fenrus_launcher_sync_with_shared_profile_ != sync_with_shared_profile;
    fenrus_launcher_override_ = preset;
    fenrus_launcher_sync_with_shared_profile_ = sync_with_shared_profile;
    refreshFenrusLauncherUi();

    if (!preset) {
        agent_overrides_.erase("fenrus");
        if (auto* current = latestProcessForAgent("fenrus"); current && !current->isDone()) {
            current->applyLaunchProfile(profileForAgent("fenrus"));
        }
        if (announce && changed) {
            addChatLine(L"System",
                L"Fenrus launcher reset to Default and now follows the shared launcher.",
                kDimText);
        }
        return;
    }

    LaunchProfile profile = buildProfileFromToolbarPreset(*preset, false);
    agent_overrides_["fenrus"] = profile;
    if (auto* current = latestProcessForAgent("fenrus"); current && !current->isDone()) {
        current->applyLaunchProfile(profile);
    }
    if (announce && changed) {
        addChatLine(L"System",
            L"Fenrus launcher set to " + toWide(launchPresetName(*preset)) + L".",
            kDimText);
    }
}

void AppWindow::syncManagedFenrusLauncherOverride() {
    if (!fenrus_launcher_sync_with_shared_profile_ || !fenrus_launcher_override_) {
        return;
    }
    LaunchProfile profile = buildProfileFromToolbarPreset(*fenrus_launcher_override_, false);
    agent_overrides_["fenrus"] = profile;
    if (auto* current = latestProcessForAgent("fenrus"); current && !current->isDone()) {
        current->applyLaunchProfile(profile);
    }
}

LaunchProfile AppWindow::profileForAgent(const std::string& agent_id) const {
    auto it = agent_overrides_.find(agent_id);
    if (it != agent_overrides_.end() && !it->second.use_default) {
        if (it->second.follow_default_launcher) {
            return mergedLaunchProfileWithDefaultLauncher(default_profile_, it->second);
        }
        return it->second;
    }
    if (isEranaId(agent_id)) {
        return eranaLaunchProfile();
    }
    LaunchProfile profile = default_profile_;
    profile.use_default = true;
    return profile;
}

void AppWindow::syncOverridesWithDefaultLauncher(const LaunchProfile& previous_default) {
    const bool shared_identity_changed =
        !launchProfileSharesLauncherIdentity(previous_default, default_profile_);
    for (auto& [agent_id, profile] : agent_overrides_) {
        if (!shouldFollowDefaultLauncherHeuristic(agent_id, profile, previous_default)) {
            continue;
        }
        profile.follow_default_launcher = true;
        if (!shared_identity_changed || isSubworkerId(agent_id)) {
            continue;
        }
        addChatLine(
            L"System",
            displayNameForAgentId(agent_id) +
                L" launcher now follows the shared default (" +
                toWide(launchPresetName(default_profile_.preset)) + L").",
            kDimText);
    }
}

void AppWindow::handleSharedLauncherChange(const LaunchProfile& previous_default) {
    syncOverridesWithDefaultLauncher(previous_default);
    if (!launchProfileSharesLauncherIdentity(previous_default, default_profile_) ||
        previous_default.model != default_profile_.model ||
        previous_default.reasoning_effort != default_profile_.reasoning_effort) {
        resumePendingAgentPrompts(L"Launcher change", false);
    }
}

void AppWindow::applyProfileToAgent(const std::string& agent_id, const LaunchProfile& profile, bool use_default) {
    if (agent_id.empty()) {
        return;
    }
    if (use_default) {
        agent_overrides_.erase(agent_id);
        if (agent_id == "fenrus") {
            fenrus_launcher_override_.reset();
            fenrus_launcher_sync_with_shared_profile_ = false;
            refreshFenrusLauncherUi();
        }
        if (auto* current = latestProcessForAgent(agent_id); current && !current->isDone()) {
            current->applyLaunchProfile(profileForAgent(agent_id));
        }
        addChatLine(L"System", L"Agent launcher reset to inherit the shared default for " + displayNameForAgentId(agent_id) + L".", kDimText);
        return;
    }

    LaunchProfile resolved = profile;
    resolved.use_default = false;
    resolved.user_explicit = true;  // user picked this preset via the UI — block auto-failover from clobbering it.
    if (resolved.follow_default_launcher) {
        resolved.model = normalizeModelForPreset(resolved.model, default_profile_.preset);
    }
    agent_overrides_[agent_id] = resolved;
    if (agent_id == "fenrus") {
        fenrus_launcher_override_ = resolved.preset;
        fenrus_launcher_sync_with_shared_profile_ = false;
        refreshFenrusLauncherUi();
    }
    if (auto* current = latestProcessForAgent(agent_id); current && !current->isDone()) {
        current->applyLaunchProfile(resolved);
    }
    addChatLine(L"System", L"Updated launcher override for " + displayNameForAgentId(agent_id) + L" to " + toWide(launchPresetName(resolved.preset)) + L".", kDimText);
}

void AppWindow::setAgentModelOverride(const std::string& agent_id,
                                      const std::string& model) {
    LaunchProfile profile = profileForAgent(agent_id);
    const LaunchPreset previous_preset = profile.preset;
    const LaunchPreset target_preset =
        inferredPresetForModelOverridePortable(model, profile.preset);
    profile.preset = target_preset;
    profile.interactive_backend = defaultSessionBackendForPresetPortable(target_preset);
    profile.model = model;
    profile.follow_default_launcher = target_preset == default_profile_.preset;
    if (target_preset != previous_preset) {
        profile.command.clear();
        profile.args.clear();
        profile.reasoning_effort = defaultReasoningEffortForPresetPortable(target_preset);
    }
    applyProfileToAgent(agent_id, profile, false);
}

void AppWindow::setAgentReasoningEffortOverride(const std::string& agent_id,
                                                const std::string& effort) {
    LaunchProfile profile = profileForAgent(agent_id);
    profile.reasoning_effort = effort;
    applyProfileToAgent(agent_id, profile, false);
}

bool AppWindow::setAgentModelOverrideForAutomation(const std::string& agent_id,
                                                   const std::string& model,
                                                   std::string& error) {
    const std::string resolved_agent = trimCopy(agent_id).empty()
        ? trimCopy(selected_agent_id_)
        : trimCopy(agent_id);
    const std::string resolved_model = trimCopy(model);
    if (resolved_agent.empty()) {
        error = "no selected agent";
        return false;
    }
    if (resolved_model.empty()) {
        error = "missing model";
        return false;
    }
    setAgentModelOverride(resolved_agent, resolved_model);
    return true;
}

bool AppWindow::applyStartupProfileForAutomation(const nlohmann::json& request,
                                                 std::string& error_code,
                                                 std::string& error_message) {
    error_code.clear();
    error_message.clear();

    const LaunchProfile previous_default = default_profile_;
    bool changed_default_profile = false;
    bool changed_team_mode = false;
    bool changed_fenrus_launcher = false;

    TeamRunMode parsed_mode = wf_->run_mode;
    std::string mode_error;
    if (parseTeamRunModeField(request, parsed_mode, mode_error)) {
        changed_team_mode = wf_->run_mode != parsed_mode;
        wf_->run_mode = parsed_mode;
    } else if (!mode_error.empty()) {
        error_code = "invalid_request";
        error_message = mode_error;
        return false;
    }

    if (const std::optional<std::string> launcher =
            optionalJsonStringField(request, {"launcher_preset", "launcher", "preset"})) {
        LaunchPreset preset = LaunchPreset::Gemini;
        std::string preset_error;
        if (!parseLaunchPresetField(*launcher, preset, preset_error)) {
            error_code = "invalid_request";
            error_message = preset_error;
            return false;
        }
        default_profile_.preset = preset;
        default_profile_.interactive_backend =
            defaultSessionBackendForPresetPortable(default_profile_.preset);
        changed_default_profile = true;
    }

    if (request.contains("dangerous_mode")) {
        if (!request["dangerous_mode"].is_boolean()) {
            error_code = "invalid_request";
            error_message = "dangerous_mode must be a boolean";
            return false;
        }
        default_profile_.dangerous_mode = request["dangerous_mode"].get<bool>();
        changed_default_profile = true;
    }

    if (const std::optional<std::string> command =
            optionalJsonStringField(request, {"command"})) {
        default_profile_.command = *command;
        default_profile_.args.clear();
        changed_default_profile = true;
    }

    if (const std::optional<std::string> args =
            optionalJsonStringField(request, {"args"})) {
        default_profile_.args = *args;
        changed_default_profile = true;
    }

    if (const std::optional<std::string> model =
            optionalJsonStringField(request, {"model"})) {
        default_profile_.model = *model;
        changed_default_profile = true;
    }

    if (const std::optional<std::string> effort =
            optionalJsonStringField(request, {"reasoning_effort"})) {
        default_profile_.reasoning_effort = *effort;
        changed_default_profile = true;
    }

    if (const std::optional<std::string> fenrus =
            optionalJsonStringField(request, {"fenrus_launcher", "fenrus",
                                              "fenrus_launcher_selection"})) {
        const std::string lower = toLowerCopy(*fenrus);
        if (lower.empty() || lower == "default" || lower == "shared" || lower == "inherit") {
            changed_fenrus_launcher = fenrus_launcher_override_.has_value() ||
                                      !fenrus_launcher_sync_with_shared_profile_;
            setFenrusLauncherSelection(std::nullopt, false, false);
        } else {
            LaunchPreset preset = LaunchPreset::Gemini;
            std::string preset_error;
            if (!parseLaunchPresetField(lower, preset, preset_error)) {
                error_code = "invalid_request";
                error_message = "fenrus_launcher " + preset_error;
                return false;
            }
            changed_fenrus_launcher = !fenrus_launcher_override_.has_value() ||
                                      fenrus_launcher_override_.value() != preset ||
                                      !fenrus_launcher_sync_with_shared_profile_;
            setFenrusLauncherSelection(preset, true, false);
        }
    }

    if (!changed_team_mode && !changed_default_profile && !changed_fenrus_launcher) {
        error_code = "invalid_request";
        error_message = "set_startup_profile requires at least one supported field";
        return false;
    }

    if (changed_default_profile) {
        default_profile_ = normalizeLaunchProfileForTeamApp(default_profile_);
        syncManagedFenrusLauncherOverride();
        const bool preset_changed = default_profile_.preset != previous_default.preset;
        const bool model_changed = default_profile_.model != previous_default.model;
        const bool effort_changed =
            default_profile_.reasoning_effort != previous_default.reasoning_effort;
        const bool command_or_risk_changed =
            default_profile_.command != previous_default.command ||
            default_profile_.args != previous_default.args ||
            default_profile_.dangerous_mode != previous_default.dangerous_mode;
        if (preset_changed || model_changed || effort_changed ||
            (command_or_risk_changed && default_profile_.preset == LaunchPreset::Codex &&
             previous_default.preset == LaunchPreset::Codex)) {
            handleSharedLauncherChange(previous_default);
        } else {
            syncOverridesWithDefaultLauncher(previous_default);
        }
    }

    refreshDefaultLauncherUi();
    refreshSessionTitleUi();
    return true;
}

bool AppWindow::switchAgentToCodexOverride(const std::string& agent_id) {
    if (agent_id.empty() || !codexCliAvailablePortable()) {
        return false;
    }

    // Respect user's explicit launcher choice — don't let auto-failover silently
    // revert it. The user can still manually switch if they want to.
    if (auto it = agent_overrides_.find(agent_id);
        it != agent_overrides_.end() && it->second.user_explicit &&
        it->second.preset != LaunchPreset::Codex) {
        addChatLine(L"System",
            displayNameForAgentId(agent_id) +
                L" stayed on " + toWide(launchPresetName(it->second.preset)) +
                L" (user-selected) despite a capacity-limit failover attempt.",
            kDimText);
        return false;
    }

    const LaunchProfile current = profileForAgent(agent_id);
    if (current.preset == LaunchPreset::Codex) {
        if (auto* current_proc = latestProcessForAgent(agent_id);
            current_proc && !current_proc->isDone()) {
            current_proc->applyLaunchProfile(current);
        }
        return true;
    }

    LaunchProfile fallback = current;
    fallback.use_default = false;
    fallback.follow_default_launcher = default_profile_.preset == LaunchPreset::Codex;
    fallback.preset = LaunchPreset::Codex;
    fallback.interactive_backend = defaultSessionBackendForPresetPortable(LaunchPreset::Codex);
    fallback.command.clear();
    fallback.args.clear();
    fallback.model.clear();
    fallback.reasoning_effort.clear();
    agent_overrides_[agent_id] = normalizeLaunchProfileForTeamApp(std::move(fallback));

    if (agent_id == "fenrus") {
        fenrus_launcher_override_ = LaunchPreset::Codex;
        fenrus_launcher_sync_with_shared_profile_ = default_profile_.preset == LaunchPreset::Codex;
        refreshFenrusLauncherUi();
    }

    if (auto* current_proc = latestProcessForAgent(agent_id); current_proc && !current_proc->isDone()) {
        current_proc->applyLaunchProfile(agent_overrides_.at(agent_id));
    }
    return true;
}

bool AppWindow::autoFailoverPendingResumeToCodex(const std::string& agent_id,
                                                 PendingResume& pending,
                                                 unsigned long long now_tick) {
    if (!team_app::looksLikeProviderCapacityFailure(pending.detail) ||
        !switchAgentToCodexOverride(agent_id)) {
        return false;
    }

    pending.wait_for_network = !wf_->network_available;
    pending.automatic_retry = true;
    pending.resume_attempts = 0;
    pending.next_retry_tick =
        wf_->network_available ? (now_tick + automaticResumeRetryDelayMs(0)) : 0;
    if (pending.detail.find("Team App automatically switched this agent to Codex.") ==
        std::string::npos) {
        pending.detail = trimCopy(
            pending.detail + " Team App automatically switched this agent to Codex.");
    }

    updateAgentStatus(agent_id, "paused");
    markRelevantSupervisorsDirty(agent_id);
    addChatLine(L"System",
        displayNameForAgentId(agent_id) +
            L" automatically switched to Codex after the previous launcher reported a capacity limit.",
        kDimText);
    return true;
}
