#include <gtest/gtest.h>

#include <cstdlib>
#include <string>

#include "team_app/launch_profile_utils.h"

namespace {

TEST(LaunchProfileUtilsTest, PreservesPortablePresetAndBackendWireLabels) {
    EXPECT_EQ(team_app::launchPresetNamePortable(LaunchPreset::ClaudeCode), "claude-code");
    EXPECT_EQ(team_app::launchPresetNamePortable(LaunchPreset::Codex), "codex");
    EXPECT_EQ(team_app::launchPresetNamePortable(LaunchPreset::ClaudeLegacy), "claude-legacy");
    EXPECT_EQ(team_app::launchPresetNamePortable(LaunchPreset::CustomLegacy), "custom-legacy");
    EXPECT_EQ(team_app::launchPresetNamePortable(LaunchPreset::Gemini), "gemini");

    EXPECT_EQ(team_app::launchPresetFromNamePortable("claude"), LaunchPreset::ClaudeLegacy);
    EXPECT_EQ(team_app::launchPresetFromNamePortable("custom"), LaunchPreset::CustomLegacy);
    EXPECT_EQ(team_app::launchPresetFromNamePortable("codex"), LaunchPreset::Codex);
    EXPECT_EQ(team_app::launchPresetFromNamePortable("gemini"), LaunchPreset::Gemini);

    EXPECT_EQ(team_app::sessionBackendNamePortable(SessionBackend::ConPty), "pty");
    EXPECT_EQ(team_app::sessionBackendNamePortable(SessionBackend::StreamJson), "stream_json");
    EXPECT_EQ(team_app::sessionBackendNamePortable(SessionBackend::LegacyPipe), "legacy");
    EXPECT_EQ(team_app::wizardBridgeModeNamePortable(WizardBridgeMode::SafeFiltered), "safe_filtered");
    EXPECT_EQ(team_app::wizardBridgeModeNamePortable(WizardBridgeMode::Broad), "broad");

    EXPECT_EQ(team_app::sessionBackendFromNamePortable("pty"), SessionBackend::ConPty);
    EXPECT_EQ(team_app::sessionBackendFromNamePortable("stream_json"), SessionBackend::StreamJson);
    EXPECT_EQ(team_app::sessionBackendFromNamePortable("legacy"), SessionBackend::LegacyPipe);
    EXPECT_EQ(team_app::wizardBridgeModeFromNamePortable("safe_filtered"),
              WizardBridgeMode::SafeFiltered);
    EXPECT_EQ(team_app::wizardBridgeModeFromNamePortable("broad"),
              WizardBridgeMode::Broad);
}

TEST(LaunchProfileUtilsTest, SerializesAndDeserializesLaunchProfilesWithoutChangingSchema) {
    LaunchProfile profile;
    profile.preset = LaunchPreset::CustomLegacy;
    profile.use_default = false;
    profile.follow_default_launcher = true;
    profile.user_explicit = true;
    profile.command = "/tmp/wizard-custom";
    profile.args = "--json --safe";
    profile.model = "gpt-5.4";
    profile.reasoning_effort = "high";
    profile.cwd = "/tmp/project";
    profile.dangerous_mode = false;
    profile.interactive_backend = SessionBackend::LegacyPipe;
    profile.wizard_bridge_mode = WizardBridgeMode::Broad;

    const auto json = team_app::serializeLaunchProfile(profile);
    EXPECT_EQ(json.at("preset"), "custom-legacy");
    EXPECT_EQ(json.at("interactive_backend"), "legacy");
    EXPECT_EQ(json.at("wizard_bridge_mode"), "broad");
    EXPECT_EQ(json.at("command"), "/tmp/wizard-custom");
    EXPECT_EQ(json.at("model"), "gpt-5.4");
    EXPECT_EQ(json.at("reasoning_effort"), "high");

    const LaunchProfile restored = team_app::deserializeLaunchProfile(json);
    EXPECT_EQ(restored.preset, profile.preset);
    EXPECT_EQ(restored.use_default, profile.use_default);
    EXPECT_EQ(restored.follow_default_launcher, profile.follow_default_launcher);
    EXPECT_EQ(restored.user_explicit, profile.user_explicit);
    EXPECT_EQ(restored.command, profile.command);
    EXPECT_EQ(restored.args, profile.args);
    EXPECT_EQ(restored.model, profile.model);
    EXPECT_EQ(restored.reasoning_effort, profile.reasoning_effort);
    EXPECT_EQ(restored.cwd, profile.cwd);
    EXPECT_EQ(restored.dangerous_mode, profile.dangerous_mode);
    EXPECT_EQ(restored.interactive_backend, profile.interactive_backend);
    EXPECT_EQ(restored.wizard_bridge_mode, profile.wizard_bridge_mode);
}

TEST(LaunchProfileUtilsTest, AppliesBestPerPresetDefaultsWithoutUiState) {
    LaunchProfile codex;
    codex.preset = LaunchPreset::Codex;
    codex = team_app::normalizeLaunchProfileDefaultsPortable(codex);
    EXPECT_EQ(codex.model, "gpt-5.3-codex");
    EXPECT_EQ(codex.reasoning_effort, "xhigh");

    LaunchProfile claude;
    claude.preset = LaunchPreset::ClaudeCode;
    claude = team_app::normalizeLaunchProfileDefaultsPortable(claude);
    EXPECT_EQ(claude.model, "best");
    EXPECT_EQ(claude.reasoning_effort, "max");
}

// RAII guard for overriding an env var within a test and restoring whatever
// was there before (or unsetting it). Keeps tests hermetic on Windows where
// _putenv is the only portable way to mutate the environment.
class ScopedEnv {
public:
    ScopedEnv(const char* key, const char* value) : key_(key) {
        if (const char* existing = std::getenv(key)) {
            prior_ = existing;
            had_prior_ = true;
        }
        setOrUnset(value);
    }
    ~ScopedEnv() {
        if (had_prior_) {
            setOrUnset(prior_.c_str());
        } else {
            setOrUnset(nullptr);
        }
    }
    ScopedEnv(const ScopedEnv&) = delete;
    ScopedEnv& operator=(const ScopedEnv&) = delete;

private:
    void setOrUnset(const char* value) {
#ifdef _WIN32
        std::string entry = std::string(key_) + "=" + (value ? value : "");
        _putenv(entry.c_str());
#else
        if (value) {
            setenv(key_, value, 1);
        } else {
            unsetenv(key_);
        }
#endif
    }

    const char* key_;
    std::string prior_;
    bool had_prior_{false};
};

TEST(LaunchProfileUtilsTest, ForceModelEnvOverridesDefaultAcrossPresets) {
    {
        ScopedEnv forced("WIZARD_TEAM_APP_FORCE_MODEL", "haiku");
        LaunchProfile claude;
        claude.preset = LaunchPreset::ClaudeCode;
        claude = team_app::normalizeLaunchProfileDefaultsPortable(claude);
        EXPECT_EQ(claude.model, "haiku");
    }
    {
        ScopedEnv forced("WIZARD_TEAM_APP_FORCE_MODEL", "gpt-5.3-codex");
        LaunchProfile codex;
        codex.preset = LaunchPreset::Codex;
        codex = team_app::normalizeLaunchProfileDefaultsPortable(codex);
        EXPECT_EQ(codex.model, "gpt-5.3-codex");
    }
    {
        // Incompatible forced value (gpt-* on ClaudeCode) must be dropped by
        // the per-preset normalizer — we fall back to the preset default rather
        // than ship an invalid model to the launcher.
        ScopedEnv forced("WIZARD_TEAM_APP_FORCE_MODEL", "gpt-5.3-codex");
        LaunchProfile claude;
        claude.preset = LaunchPreset::ClaudeCode;
        claude = team_app::normalizeLaunchProfileDefaultsPortable(claude);
        EXPECT_EQ(claude.model, "best");
    }
    {
        // Blank / whitespace-only value is ignored: user pre-set wins.
        ScopedEnv forced("WIZARD_TEAM_APP_FORCE_MODEL", "   ");
        LaunchProfile claude;
        claude.preset = LaunchPreset::ClaudeCode;
        claude.model = "opus";
        claude = team_app::normalizeLaunchProfileDefaultsPortable(claude);
        EXPECT_EQ(claude.model, "opus");
    }
}

TEST(LaunchProfileUtilsTest, InfersLauncherFamilyFromExplicitModelOverrides) {
    EXPECT_EQ(
        team_app::inferredPresetForModelOverridePortable("gpt-5.4", LaunchPreset::ClaudeLegacy),
        LaunchPreset::Codex);
    EXPECT_EQ(
        team_app::inferredPresetForModelOverridePortable("claude-3.7-sonnet", LaunchPreset::Codex),
        LaunchPreset::ClaudeCode);
    EXPECT_EQ(
        team_app::inferredPresetForModelOverridePortable("opus", LaunchPreset::ClaudeLegacy),
        LaunchPreset::ClaudeLegacy);

    EXPECT_EQ(team_app::defaultSessionBackendForPresetPortable(LaunchPreset::Codex),
              SessionBackend::ConPty);
    EXPECT_EQ(team_app::defaultSessionBackendForPresetPortable(LaunchPreset::ClaudeCode),
              SessionBackend::StreamJson);
}

namespace {

LaunchProfile makeClaudeDefault() {
    LaunchProfile p;
    p.preset = LaunchPreset::ClaudeCode;
    p.interactive_backend = SessionBackend::StreamJson;
    p.wizard_bridge_mode = WizardBridgeMode::SafeFiltered;
    return team_app::normalizeLaunchProfileDefaultsPortable(p);
}

LaunchProfile makeCodexDefault() {
    LaunchProfile p;
    p.preset = LaunchPreset::Codex;
    p.interactive_backend = SessionBackend::ConPty;
    p.wizard_bridge_mode = WizardBridgeMode::SafeFiltered;
    return team_app::normalizeLaunchProfileDefaultsPortable(p);
}

} // namespace

TEST(LaunchProfileUtilsTest, SharesLauncherIdentityIgnoresModelAndEffort) {
    LaunchProfile a = makeClaudeDefault();
    LaunchProfile b = makeClaudeDefault();
    b.model = "opus";
    b.reasoning_effort = "high";
    b.cwd = "/tmp/elsewhere";
    EXPECT_TRUE(team_app::launchProfileSharesLauncherIdentityPortable(a, b));

    b.preset = LaunchPreset::Codex;
    EXPECT_FALSE(team_app::launchProfileSharesLauncherIdentityPortable(a, b));

    LaunchProfile c = makeClaudeDefault();
    c.wizard_bridge_mode = WizardBridgeMode::Broad;
    EXPECT_FALSE(team_app::launchProfileSharesLauncherIdentityPortable(a, c));
}

TEST(LaunchProfileUtilsTest, HeuristicCatchesStickyNamedRoleOverrides) {
    const LaunchProfile previous_default = makeCodexDefault();
    LaunchProfile override_profile = previous_default;
    override_profile.use_default = false;
    override_profile.follow_default_launcher = false;
    override_profile.model = "gpt-5.3-codex";

    EXPECT_TRUE(team_app::shouldFollowDefaultLauncherHeuristicPortable(
        "erasmus", override_profile, previous_default));
    EXPECT_TRUE(team_app::shouldFollowDefaultLauncherHeuristicPortable(
        "fenrus", override_profile, previous_default));
    EXPECT_TRUE(team_app::shouldFollowDefaultLauncherHeuristicPortable(
        "worker-1-subworker-2", override_profile, previous_default));
}

TEST(LaunchProfileUtilsTest, HeuristicLeavesExplicitDifferentOverrideAlone) {
    const LaunchProfile previous_default = makeClaudeDefault();
    LaunchProfile codex_override = makeCodexDefault();
    codex_override.use_default = false;
    codex_override.follow_default_launcher = false;

    EXPECT_FALSE(team_app::shouldFollowDefaultLauncherHeuristicPortable(
        "erasmus", codex_override, previous_default));
    EXPECT_FALSE(team_app::shouldFollowDefaultLauncherHeuristicPortable(
        "fenrus", codex_override, previous_default));
}

TEST(LaunchProfileUtilsTest, HeuristicSkipsProfilesAlreadyFollowingDefault) {
    const LaunchProfile previous_default = makeClaudeDefault();
    LaunchProfile follower = previous_default;
    follower.use_default = false;
    follower.follow_default_launcher = true;
    EXPECT_FALSE(team_app::shouldFollowDefaultLauncherHeuristicPortable(
        "erasmus", follower, previous_default));

    LaunchProfile shared = previous_default;
    shared.use_default = true;
    shared.follow_default_launcher = false;
    EXPECT_FALSE(team_app::shouldFollowDefaultLauncherHeuristicPortable(
        "erasmus", shared, previous_default));
}

TEST(LaunchProfileUtilsTest, HeuristicRejectsUnmanagedAgentIds) {
    const LaunchProfile previous_default = makeClaudeDefault();
    LaunchProfile override_profile = previous_default;
    override_profile.use_default = false;
    override_profile.follow_default_launcher = false;
    EXPECT_FALSE(team_app::shouldFollowDefaultLauncherHeuristicPortable(
        "leader", override_profile, previous_default));
    EXPECT_FALSE(team_app::shouldFollowDefaultLauncherHeuristicPortable(
        "worker1", override_profile, previous_default));
    EXPECT_FALSE(team_app::shouldFollowDefaultLauncherHeuristicPortable(
        "", override_profile, previous_default));
}

TEST(LaunchProfileUtilsTest, BuildsPortableCommandPreviewWithoutPlatformSpecificRenames) {
    LaunchProfile profile;
    profile.command = "/opt/custom/bin/wizard";
    EXPECT_EQ(team_app::resolvedLaunchCommandPreviewPortable(profile), "/opt/custom/bin/wizard");

    profile.command.clear();
    profile.preset = LaunchPreset::ClaudeLegacy;
    EXPECT_EQ(team_app::resolvedLaunchCommandPreviewPortable(profile), "claude");

    profile.preset = LaunchPreset::Gemini;
    EXPECT_EQ(team_app::resolvedLaunchCommandPreviewPortable(profile), "gemini");

    profile.preset = LaunchPreset::CustomLegacy;
#ifdef _WIN32
    EXPECT_EQ(team_app::resolvedLaunchCommandPreviewPortable(profile), "cmd.exe");
#else
    EXPECT_EQ(team_app::resolvedLaunchCommandPreviewPortable(profile), "/bin/sh");
#endif
}

} // namespace
