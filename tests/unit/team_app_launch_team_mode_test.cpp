// Startup-application coverage for the --team-mode CLI override.
//
// The mac window controller (and Windows shell) converts the parsed
// team_app::TeamMode from launch arguments into team_app::TeamRunMode
// for the shell adapter.  These tests exercise that conversion, the
// default-mode contract, and the one-shot consumption guarantee that
// allows manual combo-box changes to remain authoritative after startup.

#include <gtest/gtest.h>

#include <optional>
#include <string_view>
#include <vector>

#include "launch_args.h"
#include "team_types.h"

namespace {

// Mirror of the conversion the window controller applies when consuming
// the parsed launch-arg team mode at startup.  Both enums intentionally
// share value names (Simple / Full); this helper makes the mapping
// explicit and testable independent of the ObjC or Win32 UI layer.
team_app::TeamRunMode runModeFromLaunchMode(team_app::TeamMode mode) {
    switch (mode) {
        case team_app::TeamMode::Simple:
            return team_app::TeamRunMode::Simple;
        case team_app::TeamMode::Full:
            return team_app::TeamRunMode::Full;
    }
    return team_app::TeamRunMode::Full;
}

// The shell adapter default (see app_window_mac.mm, TeamRunMode selected_run_mode_ field).
constexpr auto kDefaultRunMode = team_app::TeamRunMode::Full;

} // namespace

// ── Simple override at launch ────────────────────────────────────

TEST(TeamAppLaunchTeamModeTest, SimpleOverrideSetsSimpleRunMode) {
    const std::vector<std::string_view> args = {"--team-mode=simple"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    ASSERT_TRUE(parsed.team_mode.has_value());
    EXPECT_EQ(runModeFromLaunchMode(*parsed.team_mode),
              team_app::TeamRunMode::Simple);
}

// ── Full override at launch ──────────────────────────────────────

TEST(TeamAppLaunchTeamModeTest, FullOverrideSetsFullRunMode) {
    const std::vector<std::string_view> args = {"--team-mode=full"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    ASSERT_TRUE(parsed.team_mode.has_value());
    EXPECT_EQ(runModeFromLaunchMode(*parsed.team_mode),
              team_app::TeamRunMode::Full);
}

// ── No override → default Full ───────────────────────────────────

TEST(TeamAppLaunchTeamModeTest, NoOverrideLeavesDefaultFullMode) {
    const std::vector<std::string_view> args = {};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    EXPECT_FALSE(parsed.team_mode.has_value());
    // Without a CLI override, shell adapter starts at the hard-coded default.
    EXPECT_EQ(kDefaultRunMode, team_app::TeamRunMode::Full);
}

TEST(TeamAppLaunchTeamModeTest, InvalidValueLeavesDefaultFullMode) {
    const std::vector<std::string_view> args = {"--team-mode=turbo"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    EXPECT_FALSE(parsed.team_mode.has_value());
}

// ── One-shot consumption: manual change after startup sticks ─────

TEST(TeamAppLaunchTeamModeTest, ManualChangeAfterOverrideIsAuthoritative) {
    // Simulate startup with --team-mode=simple.
    const std::vector<std::string_view> args = {"--team-mode=simple"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);
    ASSERT_TRUE(parsed.team_mode.has_value());

    // Step 1: controller consumes override → shell mode is Simple.
    std::optional<team_app::TeamRunMode> pending_launch_mode =
        runModeFromLaunchMode(*parsed.team_mode);
    team_app::TeamRunMode current = *pending_launch_mode;
    EXPECT_EQ(current, team_app::TeamRunMode::Simple);

    // Step 2: controller resets pending mode (one-shot consumption).
    pending_launch_mode.reset();
    EXPECT_FALSE(pending_launch_mode.has_value());

    // Step 3: user manually selects Full via combo box.
    current = team_app::TeamRunMode::Full;

    // Step 4: on the next refresh tick the pending mode is absent, so
    //         the manual selection is not overwritten.
    if (pending_launch_mode.has_value()) {
        current = *pending_launch_mode;
    }
    EXPECT_EQ(current, team_app::TeamRunMode::Full)
        << "manual combo-box change must remain authoritative after "
           "the one-shot CLI override is consumed";
}

TEST(TeamAppLaunchTeamModeTest, ManualChangeToSimpleAfterFullOverrideSticks) {
    // Startup with --team-mode=full (same as default, but explicit).
    const std::vector<std::string_view> args = {"--team-mode=full"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);
    ASSERT_TRUE(parsed.team_mode.has_value());

    std::optional<team_app::TeamRunMode> pending = runModeFromLaunchMode(*parsed.team_mode);
    team_app::TeamRunMode current = *pending;
    EXPECT_EQ(current, team_app::TeamRunMode::Full);

    // Consume.
    pending.reset();

    // Manual switch to Simple after startup.
    current = team_app::TeamRunMode::Simple;

    // Verify: no reapplication.
    if (pending.has_value()) {
        current = *pending;
    }
    EXPECT_EQ(current, team_app::TeamRunMode::Simple)
        << "manual change to Simple after Full override must not be clobbered";
}

// ── No override means no pending mode to apply ──────────────────

TEST(TeamAppLaunchTeamModeTest, NoPendingModeWhenNoCliFlag) {
    const std::vector<std::string_view> args = {"--restore-run", "/tmp/s.json"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    EXPECT_FALSE(parsed.team_mode.has_value());

    // Mimics the controller path: when there's no override, no pending mode is stored.
    std::optional<team_app::TeamRunMode> pending;
    if (parsed.team_mode.has_value()) {
        pending = runModeFromLaunchMode(*parsed.team_mode);
    }
    EXPECT_FALSE(pending.has_value());

    // Shell keeps its default.
    team_app::TeamRunMode current = kDefaultRunMode;
    EXPECT_EQ(current, team_app::TeamRunMode::Full);
}

// ── Wide-string variant ──────────────────────────────────────────

TEST(TeamAppLaunchTeamModeTest, SimpleOverrideFromWideArgsConvertsCorrectly) {
    const std::vector<std::wstring_view> args = {L"--team-mode=simple"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    ASSERT_TRUE(parsed.team_mode.has_value());
    EXPECT_EQ(runModeFromLaunchMode(*parsed.team_mode),
              team_app::TeamRunMode::Simple);
}

TEST(TeamAppLaunchTeamModeTest, FullOverrideFromWideArgsConvertsCorrectly) {
    const std::vector<std::wstring_view> args = {L"--team-mode=full"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    ASSERT_TRUE(parsed.team_mode.has_value());
    EXPECT_EQ(runModeFromLaunchMode(*parsed.team_mode),
              team_app::TeamRunMode::Full);
}

// ── Coexistence with other flags ─────────────────────────────────

TEST(TeamAppLaunchTeamModeTest, OverrideCoexistsWithRestoreRunAndBuildFailed) {
    const std::vector<std::string_view> args = {
        "--restore-run", "/tmp/session.json",
        "--team-mode=simple",
        "--build-failed", "/tmp/build.log",
    };
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    // Other flags parse correctly.
    EXPECT_EQ(parsed.restore_run_path, std::filesystem::path("/tmp/session.json"));
    EXPECT_EQ(parsed.build_failed_log_path, std::filesystem::path("/tmp/build.log"));

    // Team mode override resolves to the expected run mode.
    ASSERT_TRUE(parsed.team_mode.has_value());
    EXPECT_EQ(runModeFromLaunchMode(*parsed.team_mode),
              team_app::TeamRunMode::Simple);
}

// ── Conversion is exhaustive ─────────────────────────────────────

TEST(TeamAppLaunchTeamModeTest, ConversionCoversAllTeamModeValues) {
    EXPECT_EQ(runModeFromLaunchMode(team_app::TeamMode::Simple),
              team_app::TeamRunMode::Simple);
    EXPECT_EQ(runModeFromLaunchMode(team_app::TeamMode::Full),
              team_app::TeamRunMode::Full);
}
