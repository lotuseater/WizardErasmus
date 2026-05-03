#pragma once

#include "launch_profile.h"

#include <map>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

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
[[nodiscard]] std::string resolveWizardPwshExePortable();

// Identity of the launcher (preset family) only — ignores model/effort/cwd.
// Used to detect when two profiles would spawn the same CLI.
[[nodiscard]] bool launchProfileSharesLauncherIdentityPortable(const LaunchProfile& a,
                                                               const LaunchProfile& b);

// True when a managed agent's override looks like it was inherited from
// `reference_default` rather than explicitly chosen by the user, so flipping
// follow_default_launcher=true is safe. Managed roles today are subworkers plus
// the two named roles "erasmus" and "fenrus".
[[nodiscard]] bool shouldFollowDefaultLauncherHeuristicPortable(
    const std::string& agent_id,
    const LaunchProfile& override_profile,
    const LaunchProfile& reference_default);

// Clear stale auto-failover overrides on session restore.
// When switchAgentToCodexOverride fires during a session, it sets
// follow_default_launcher=false so the override persists.  On the next
// session restore these agents stay on the failover preset even though the
// saved default may be different.  This resets non-user-explicit overrides
// that diverge from `restored_default` back to follow_default_launcher=true.
// Returns the agent IDs that were reset (caller can log them).
[[nodiscard]] std::vector<std::string> clearStaleFailoverOverridesPortable(
    std::map<std::string, LaunchProfile>& overrides,
    const LaunchProfile& restored_default,
    const std::optional<std::vector<std::string>>& stale_failover_candidates = std::nullopt);

} // namespace team_app
