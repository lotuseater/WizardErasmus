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
