#include <gtest/gtest.h>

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
