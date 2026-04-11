#pragma once

#include "launch_profile.h"

#include <string>
#include <string_view>

#include <nlohmann/json.hpp>

namespace team_app {

[[nodiscard]] std::string launchPresetNamePortable(LaunchPreset preset);
[[nodiscard]] LaunchPreset launchPresetFromNamePortable(std::string value);
[[nodiscard]] std::string sessionBackendNamePortable(SessionBackend backend);
[[nodiscard]] SessionBackend sessionBackendFromNamePortable(std::string value);
[[nodiscard]] std::string wizardBridgeModeNamePortable(WizardBridgeMode mode);
[[nodiscard]] WizardBridgeMode wizardBridgeModeFromNamePortable(std::string value);

[[nodiscard]] nlohmann::json serializeLaunchProfile(const LaunchProfile& profile);
[[nodiscard]] LaunchProfile deserializeLaunchProfile(const nlohmann::json& payload);
[[nodiscard]] std::string defaultModelForPresetPortable(LaunchPreset preset);
[[nodiscard]] std::string defaultReasoningEffortForPresetPortable(LaunchPreset preset);
[[nodiscard]] SessionBackend defaultSessionBackendForPresetPortable(LaunchPreset preset);
[[nodiscard]] LaunchPreset inferredPresetForModelOverridePortable(std::string_view model,
                                                                  LaunchPreset fallback_preset);
[[nodiscard]] LaunchProfile normalizeLaunchProfileDefaultsPortable(LaunchProfile profile);

[[nodiscard]] std::string resolveCodexCliPathPortable();
[[nodiscard]] std::string resolveClaudeCliPathPortable();
[[nodiscard]] bool codexCliAvailablePortable();
[[nodiscard]] bool claudeCliAvailablePortable();

[[nodiscard]] std::string resolvedLaunchCommandPreviewPortable(const LaunchProfile& profile);

} // namespace team_app
