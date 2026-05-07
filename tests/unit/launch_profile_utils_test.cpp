#include <gtest/gtest.h>

#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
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
    profile.model = "gpt-5.5";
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
    EXPECT_EQ(json.at("model"), "gpt-5.5");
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
    EXPECT_EQ(codex.model, "gpt-5.5");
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

class ScopedTempDir {
public:
    explicit ScopedTempDir(std::string stem)
        : path_(std::filesystem::temp_directory_path() /
                (std::move(stem) + "_" +
                 std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()))) {
        std::filesystem::create_directories(path_);
    }

    ~ScopedTempDir() {
        std::error_code ec;
        std::filesystem::remove_all(path_, ec);
    }

    [[nodiscard]] const std::filesystem::path& path() const { return path_; }

private:
    std::filesystem::path path_;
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
        ScopedEnv forced("WIZARD_TEAM_APP_FORCE_MODEL", "gpt-5.5");
        LaunchProfile codex;
        codex.preset = LaunchPreset::Codex;
        codex = team_app::normalizeLaunchProfileDefaultsPortable(codex);
        EXPECT_EQ(codex.model, "gpt-5.5");
    }
    {
        // Incompatible forced value (gpt-* on ClaudeCode) must be dropped by
        // the per-preset normalizer — we fall back to the preset default rather
        // than ship an invalid model to the launcher.
        ScopedEnv forced("WIZARD_TEAM_APP_FORCE_MODEL", "gpt-5.5");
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

TEST(LaunchProfileUtilsTest, ForceReasoningEffortEnvOverridesDefault) {
    {
        ScopedEnv forced("WIZARD_TEAM_APP_FORCE_REASONING_EFFORT", "low");
        LaunchProfile codex;
        codex.preset = LaunchPreset::Codex;
        codex = team_app::normalizeLaunchProfileDefaultsPortable(codex);
        EXPECT_EQ(codex.reasoning_effort, "low");
    }
    {
        ScopedEnv forced("WIZARD_TEAM_APP_FORCE_REASONING_EFFORT", "   ");
        LaunchProfile codex;
        codex.preset = LaunchPreset::Codex;
        codex.reasoning_effort = "high";
        codex = team_app::normalizeLaunchProfileDefaultsPortable(codex);
        EXPECT_EQ(codex.reasoning_effort, "high");
    }
}

TEST(LaunchProfileUtilsTest, ResolveWizardPwshExePortablePrefersExplicitOverride) {
    ScopedTempDir sandbox("wizard_pwsh_resolver_explicit");
    const std::filesystem::path explicit_pwsh = sandbox.path() / "custom" / "pwsh.exe";
    std::filesystem::create_directories(explicit_pwsh.parent_path());
    {
        std::ofstream out(explicit_pwsh, std::ios::binary | std::ios::trunc);
        ASSERT_TRUE(out.good());
    }

    const std::string explicit_value = explicit_pwsh.string();
    ScopedEnv explicit_env("WIZARD_PWSH_EXE", explicit_value.c_str());
    EXPECT_EQ(team_app::resolveWizardPwshExePortable(), explicit_value);
}

TEST(LaunchProfileUtilsTest, ResolveWizardPwshExePortablePrefersLocalCheckoutWithManagedFeatures) {
    ScopedTempDir sandbox("wizard_pwsh_resolver_checkout");
    const std::filesystem::path home = sandbox.path() / "user";
    const std::filesystem::path publish = home / "Documents" / "GitHub" / "PowerShell" /
        "src" / "powershell-win-core" / "bin" / "Release" / "net11.0" /
        "win7-x64" / "publish";
    const std::filesystem::path pwsh_exe = publish / "pwsh.exe";
    const std::filesystem::path module_script =
        publish / "Modules" / "Microsoft.PowerShell.Wizard" / "Start-WizardManagedTerminal.ps1";

    std::filesystem::create_directories(module_script.parent_path());
    {
        std::ofstream out(pwsh_exe, std::ios::binary | std::ios::trunc);
        ASSERT_TRUE(out.good());
    }
    {
        std::ofstream out(module_script, std::ios::binary | std::ios::trunc);
        ASSERT_TRUE(out.good());
        out << "WtTabColor\nPSModuleAnalysisCachePath\n--tabColor\nCommandScript\nteamapp\nShellPid\n";
    }

    const std::string userprofile_value = home.string();
    const std::string blank_value;
    const std::string system_root_value = (sandbox.path() / "windows").string();
    ScopedEnv userprofile("USERPROFILE", userprofile_value.c_str());
    ScopedEnv explicit_env("WIZARD_PWSH_EXE", blank_value.c_str());
    ScopedEnv system_root("SystemRoot", system_root_value.c_str());
    EXPECT_EQ(team_app::resolveWizardPwshExePortable(), pwsh_exe.string());
}

TEST(LaunchProfileUtilsTest, ResolveWizardPwshExePortableSkipsCheckoutWithoutTeamAppCommandScript) {
    ScopedTempDir sandbox("wizard_pwsh_resolver_stale_checkout");
    const std::filesystem::path home = sandbox.path() / "user";
    const std::filesystem::path publish = home / "Documents" / "GitHub" / "PowerShell" /
        "src" / "powershell-win-core" / "bin" / "Release" / "net11.0" /
        "win7-x64" / "publish";
    const std::filesystem::path pwsh_exe = publish / "pwsh.exe";
    const std::filesystem::path module_script =
        publish / "Modules" / "Microsoft.PowerShell.Wizard" / "Start-WizardManagedTerminal.ps1";

    std::filesystem::create_directories(module_script.parent_path());
    {
        std::ofstream out(pwsh_exe, std::ios::binary | std::ios::trunc);
        ASSERT_TRUE(out.good());
    }
    {
        std::ofstream out(module_script, std::ios::binary | std::ios::trunc);
        ASSERT_TRUE(out.good());
        out << "WtTabColor\nPSModuleAnalysisCachePath\n--tabColor\n";
    }

    const std::string userprofile_value = home.string();
    const std::string blank_value;
    const std::string system_root_value = (sandbox.path() / "windows").string();
    ScopedEnv userprofile("USERPROFILE", userprofile_value.c_str());
    ScopedEnv explicit_env("WIZARD_PWSH_EXE", blank_value.c_str());
    ScopedEnv system_root("SystemRoot", system_root_value.c_str());
    EXPECT_EQ(team_app::resolveWizardPwshExePortable(), "powershell.exe");
}

TEST(LaunchProfileUtilsTest, ResolveWizardPwshExePortableSupportsCheckoutBinLayout) {
    ScopedTempDir sandbox("wizard_pwsh_resolver_bin_checkout");
    const std::filesystem::path home = sandbox.path() / "user";
    const std::filesystem::path publish = home / "Documents" / "GitHub" / "PowerShell" / "bin";
    const std::filesystem::path pwsh_exe = publish / "pwsh.exe";
    const std::filesystem::path module_script =
        publish / "Modules" / "Microsoft.PowerShell.Wizard" / "Start-WizardManagedTerminal.ps1";

    std::filesystem::create_directories(module_script.parent_path());
    {
        std::ofstream out(pwsh_exe, std::ios::binary | std::ios::trunc);
        ASSERT_TRUE(out.good());
    }
    {
        std::ofstream out(module_script, std::ios::binary | std::ios::trunc);
        ASSERT_TRUE(out.good());
        out << "WtTabColor\nPSModuleAnalysisCachePath\n--tabColor\nCommandScript\nteamapp\nShellPid\n";
    }

    const std::string userprofile_value = home.string();
    const std::string blank_value;
    const std::string system_root_value = (sandbox.path() / "windows").string();
    ScopedEnv userprofile("USERPROFILE", userprofile_value.c_str());
    ScopedEnv explicit_env("WIZARD_PWSH_EXE", blank_value.c_str());
    ScopedEnv system_root("SystemRoot", system_root_value.c_str());
    EXPECT_EQ(team_app::resolveWizardPwshExePortable(), pwsh_exe.string());
}

TEST(LaunchProfileUtilsTest, ResolveWizardPwshExePortableFallsBackToStockPowerShellWhenNoCheckoutExists) {
    ScopedTempDir sandbox("wizard_pwsh_resolver_stock");
    const std::filesystem::path home = sandbox.path() / "user";
    const std::filesystem::path windows_root = sandbox.path() / "windows";
    const std::string userprofile_value = home.string();
    const std::string system_root_value = windows_root.string();
    const std::string blank_value;
    ScopedEnv userprofile("USERPROFILE", userprofile_value.c_str());
    ScopedEnv explicit_env("WIZARD_PWSH_EXE", blank_value.c_str());
    ScopedEnv system_root("SystemRoot", system_root_value.c_str());
    EXPECT_EQ(team_app::resolveWizardPwshExePortable(), "powershell.exe");
}

TEST(LaunchProfileUtilsTest, InfersLauncherFamilyFromExplicitModelOverrides) {
    EXPECT_EQ(
        team_app::inferredPresetForModelOverridePortable("gpt-5.5", LaunchPreset::ClaudeLegacy),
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
    override_profile.model = "gpt-5.5";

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

TEST(LaunchProfileUtilsTest, ClearStaleFailoverErasesStickyCodexOverrideOnClaudeDefault) {
    // Regression: worker-1 paused on a Codex failover after Claude hit a
    // capacity error; on restore the codex override stayed sticky and the
    // resume loop kept re-launching the broken codex preset. Erase semantics
    // mean profileForAgent() falls back to the default (use_default=true).
    std::map<std::string, LaunchProfile> overrides;
    LaunchProfile codex_override = makeCodexDefault();
    codex_override.use_default = false;
    codex_override.follow_default_launcher = false;
    codex_override.user_explicit = false;
    overrides["worker-1"] = codex_override;

    const auto reset_ids =
        team_app::clearStaleFailoverOverridesPortable(
            overrides, makeClaudeDefault(), std::vector<std::string>{"worker-1"});

    ASSERT_EQ(reset_ids.size(), 1u);
    EXPECT_EQ(reset_ids.front(), "worker-1");
    EXPECT_EQ(overrides.count("worker-1"), 0u);
}

TEST(LaunchProfileUtilsTest, ClearStaleFailoverPreservesUserExplicitOverrides) {
    std::map<std::string, LaunchProfile> overrides;
    LaunchProfile codex_override = makeCodexDefault();
    codex_override.use_default = false;
    codex_override.follow_default_launcher = false;
    codex_override.user_explicit = true; // user picked Codex on purpose
    overrides["worker-1"] = codex_override;

    const auto reset_ids =
        team_app::clearStaleFailoverOverridesPortable(
            overrides, makeClaudeDefault(), std::vector<std::string>{"worker-1"});

    EXPECT_TRUE(reset_ids.empty());
    EXPECT_EQ(overrides.count("worker-1"), 1u);
    EXPECT_EQ(overrides["worker-1"].preset, LaunchPreset::Codex);
}

TEST(LaunchProfileUtilsTest, ClearStaleFailoverPreservesMatchingIdentity) {
    // Override matches default launcher family — nothing to clean up.
    std::map<std::string, LaunchProfile> overrides;
    LaunchProfile codex_override = makeCodexDefault();
    codex_override.use_default = false;
    codex_override.follow_default_launcher = false;
    overrides["worker-1"] = codex_override;

    const auto reset_ids =
        team_app::clearStaleFailoverOverridesPortable(
            overrides, makeCodexDefault(), std::vector<std::string>{"worker-1"});

    EXPECT_TRUE(reset_ids.empty());
    EXPECT_EQ(overrides.count("worker-1"), 1u);
}

TEST(LaunchProfileUtilsTest, ClearStaleFailoverPreservesUseDefaultOverrides) {
    // use_default=true profiles already follow the default — leave alone.
    std::map<std::string, LaunchProfile> overrides;
    LaunchProfile follower;
    follower.preset = LaunchPreset::Codex;
    follower.use_default = true;
    follower.follow_default_launcher = false;
    overrides["worker-1"] = follower;

    const auto reset_ids =
        team_app::clearStaleFailoverOverridesPortable(
            overrides, makeClaudeDefault(), std::vector<std::string>{"worker-1"});

    EXPECT_TRUE(reset_ids.empty());
    EXPECT_EQ(overrides.count("worker-1"), 1u);
}

TEST(LaunchProfileUtilsTest, ClearStaleFailoverIgnoresUnmanagedAgentIds) {
    // Only worker / subworker / leader (erasmus, fenrus) IDs are in scope.
    // Anything else was chosen by some other code path — leave it alone.
    std::map<std::string, LaunchProfile> overrides;
    LaunchProfile codex_override = makeCodexDefault();
    codex_override.use_default = false;
    codex_override.follow_default_launcher = false;
    overrides["agent-1"] = codex_override;
    overrides["custom-instance"] = codex_override;

    const auto reset_ids =
        team_app::clearStaleFailoverOverridesPortable(
            overrides,
            makeClaudeDefault(),
            std::vector<std::string>{"agent-1", "custom-instance"});

    EXPECT_TRUE(reset_ids.empty());
    EXPECT_EQ(overrides.count("agent-1"), 1u);
    EXPECT_EQ(overrides.count("custom-instance"), 1u);
}

TEST(LaunchProfileUtilsTest, ClearStaleFailoverErasesAlreadyFlippedStaleOverrides) {
    // Older sessions ran the previous fix that only set follow_default_launcher=true.
    // Those entries still leak the stale codex preset/model into saved state.
    // The current pass should erase them too so every code path sees the default.
    std::map<std::string, LaunchProfile> overrides;
    LaunchProfile already_flipped = makeCodexDefault();
    already_flipped.use_default = false;
    already_flipped.follow_default_launcher = true; // previous fix flipped this
    already_flipped.user_explicit = false;
    overrides["worker-1"] = already_flipped;
    overrides["worker-2-subworker-1"] = already_flipped;
    overrides["erasmus"] = already_flipped;

    const auto reset_ids =
        team_app::clearStaleFailoverOverridesPortable(
            overrides,
            makeClaudeDefault(),
            std::vector<std::string>{"worker-1", "worker-2-subworker-1", "erasmus"});

    EXPECT_EQ(reset_ids.size(), 3u);
    EXPECT_EQ(overrides.count("worker-1"), 0u);
    EXPECT_EQ(overrides.count("worker-2-subworker-1"), 0u);
    EXPECT_EQ(overrides.count("erasmus"), 0u);
}

TEST(LaunchProfileUtilsTest, ClearStaleFailoverPreservesNonCandidateCodexOverride) {
    std::map<std::string, LaunchProfile> overrides;
    LaunchProfile codex_override = makeCodexDefault();
    codex_override.use_default = false;
    codex_override.follow_default_launcher = false;
    codex_override.user_explicit = false;
    overrides["erasmus"] = codex_override;

    const auto reset_ids =
        team_app::clearStaleFailoverOverridesPortable(
            overrides, makeClaudeDefault(), std::vector<std::string>{"worker-1"});

    EXPECT_TRUE(reset_ids.empty());
    EXPECT_EQ(overrides.count("erasmus"), 1u);
    EXPECT_EQ(overrides.at("erasmus").preset, LaunchPreset::Codex);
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
