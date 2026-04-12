#include <gtest/gtest.h>

#include <string_view>
#include <vector>

#include "launch_args.h"

TEST(TeamAppLaunchArgsTest, ParsesRestoreAndBuildFailedFlagsFromUtf8Args) {
    const std::vector<std::string_view> args = {
        "--restore-run",
        "/tmp/session_restore.json",
        "--build-failed",
        "/tmp/build.log",
    };

    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    EXPECT_EQ(parsed.restore_run_path, std::filesystem::path("/tmp/session_restore.json"));
    EXPECT_EQ(parsed.build_failed_log_path, std::filesystem::path("/tmp/build.log"));
}

TEST(TeamAppLaunchArgsTest, ParsesRestoreAndBuildFailedFlagsFromWideArgs) {
    const std::vector<std::wstring_view> args = {
        L"--restore-run",
        L"C:/tmp/session_restore.json",
        L"--build-failed",
        L"C:/tmp/build.log",
    };

    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    EXPECT_EQ(parsed.restore_run_path, std::filesystem::path(L"C:/tmp/session_restore.json"));
    EXPECT_EQ(parsed.build_failed_log_path, std::filesystem::path(L"C:/tmp/build.log"));
}

TEST(TeamAppLaunchArgsTest, IgnoresFlagsWithoutValues) {
    const std::vector<std::string_view> args = {
        "--restore-run",
        "--build-failed",
    };

    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    EXPECT_TRUE(parsed.restore_run_path.empty());
    EXPECT_TRUE(parsed.build_failed_log_path.empty());
}

// ── --team-mode tests (UTF-8) ────────────────────────────────────

TEST(TeamAppLaunchArgsTest, ParsesTeamModeSimpleFromUtf8Args) {
    const std::vector<std::string_view> args = {"--team-mode=simple"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    ASSERT_TRUE(parsed.team_mode.has_value());
    EXPECT_EQ(*parsed.team_mode, team_app::TeamMode::Simple);
}

TEST(TeamAppLaunchArgsTest, ParsesTeamModeFullFromUtf8Args) {
    const std::vector<std::string_view> args = {"--team-mode=full"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    ASSERT_TRUE(parsed.team_mode.has_value());
    EXPECT_EQ(*parsed.team_mode, team_app::TeamMode::Full);
}

// ── --team-mode tests (wide) ─────────────────────────────────────

TEST(TeamAppLaunchArgsTest, ParsesTeamModeSimpleFromWideArgs) {
    const std::vector<std::wstring_view> args = {L"--team-mode=simple"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    ASSERT_TRUE(parsed.team_mode.has_value());
    EXPECT_EQ(*parsed.team_mode, team_app::TeamMode::Simple);
}

TEST(TeamAppLaunchArgsTest, ParsesTeamModeFullFromWideArgs) {
    const std::vector<std::wstring_view> args = {L"--team-mode=full"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    ASSERT_TRUE(parsed.team_mode.has_value());
    EXPECT_EQ(*parsed.team_mode, team_app::TeamMode::Full);
}

// ── Invalid / missing --team-mode ────────────────────────────────

TEST(TeamAppLaunchArgsTest, InvalidTeamModeValueLeavesOverrideUnset) {
    const std::vector<std::string_view> args = {"--team-mode=turbo"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    EXPECT_FALSE(parsed.team_mode.has_value());
}

TEST(TeamAppLaunchArgsTest, TeamModeFlagWithoutValueLeavesOverrideUnset) {
    const std::vector<std::string_view> args = {"--team-mode"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    EXPECT_FALSE(parsed.team_mode.has_value());
}

TEST(TeamAppLaunchArgsTest, TeamModeWithEmptyValueLeavesOverrideUnset) {
    const std::vector<std::string_view> args = {"--team-mode="};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    EXPECT_FALSE(parsed.team_mode.has_value());
}

TEST(TeamAppLaunchArgsTest, NoTeamModeFlagLeavesOverrideUnset) {
    const std::vector<std::string_view> args = {};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    EXPECT_FALSE(parsed.team_mode.has_value());
}

// ── Coexistence with existing flags ──────────────────────────────

TEST(TeamAppLaunchArgsTest, TeamModeCoexistsWithRestoreRunAndBuildFailed) {
    const std::vector<std::string_view> args = {
        "--restore-run",
        "/tmp/session.json",
        "--team-mode=simple",
        "--build-failed",
        "/tmp/build.log",
    };

    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    EXPECT_EQ(parsed.restore_run_path, std::filesystem::path("/tmp/session.json"));
    EXPECT_EQ(parsed.build_failed_log_path, std::filesystem::path("/tmp/build.log"));
    ASSERT_TRUE(parsed.team_mode.has_value());
    EXPECT_EQ(*parsed.team_mode, team_app::TeamMode::Simple);
}

TEST(TeamAppLaunchArgsTest, TeamModeFullCoexistsWithRestoreRunWideArgs) {
    const std::vector<std::wstring_view> args = {
        L"--team-mode=full",
        L"--restore-run",
        L"/tmp/session.json",
    };

    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    ASSERT_TRUE(parsed.team_mode.has_value());
    EXPECT_EQ(*parsed.team_mode, team_app::TeamMode::Full);
    EXPECT_EQ(parsed.restore_run_path, std::filesystem::path(L"/tmp/session.json"));
}

TEST(TeamAppLaunchArgsTest, InvalidTeamModeDoesNotAffectOtherFlags) {
    const std::vector<std::string_view> args = {
        "--build-failed",
        "/tmp/build.log",
        "--team-mode=bogus",
        "--restore-run",
        "/tmp/session.json",
    };

    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    EXPECT_FALSE(parsed.team_mode.has_value());
    EXPECT_EQ(parsed.restore_run_path, std::filesystem::path("/tmp/session.json"));
    EXPECT_EQ(parsed.build_failed_log_path, std::filesystem::path("/tmp/build.log"));
}

// ── Case sensitivity ─────────────────────────────────────────────

TEST(TeamAppLaunchArgsTest, TeamModeValueIsCaseSensitiveMixedCase) {
    const std::vector<std::string_view> args = {"--team-mode=Simple"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    EXPECT_FALSE(parsed.team_mode.has_value());
}

TEST(TeamAppLaunchArgsTest, TeamModeValueIsCaseSensitiveUpperCase) {
    const std::vector<std::string_view> args = {"--team-mode=FULL"};
    const auto parsed = team_app::parseTeamAppLaunchArguments(args);

    EXPECT_FALSE(parsed.team_mode.has_value());
}
