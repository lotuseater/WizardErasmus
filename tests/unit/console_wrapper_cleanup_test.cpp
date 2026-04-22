#include <gtest/gtest.h>

#include "team_app/console_wrapper_cleanup.h"

TEST(ConsoleWrapperCleanupTest, BuildsUniqueGuiDefaultPrefix) {
    EXPECT_EQ(team_app::buildDefaultGuiAutomationPrefix(26572), "_auto_gui_26572");
}

TEST(ConsoleWrapperCleanupTest, BuildsUniqueConsoleDefaultPrefix) {
    EXPECT_EQ(team_app::buildDefaultConsoleAutomationPrefix(26572), "_console_26572");
}

TEST(ConsoleWrapperCleanupTest, BuildsUniquePerWrapperConsolePrefix) {
    EXPECT_EQ(team_app::buildWrapperConsoleAutomationPrefix("_auto", 26572),
              "_auto_console_26572");
    EXPECT_EQ(team_app::buildWrapperConsoleAutomationPrefix("", 26572),
              "_auto_gui_wrapper_console_26572");
}

TEST(ConsoleWrapperCleanupTest, KeepsOtherLiveWrappersConsoleChild) {
    EXPECT_FALSE(team_app::shouldTerminateWrapperConsoleChild(
        21612,
        "_auto_console_21612",
        6544,
        "_auto_console_18748",
        18748,
        true));
}

TEST(ConsoleWrapperCleanupTest, TerminatesOrphanedConsoleChild) {
    EXPECT_TRUE(team_app::shouldTerminateWrapperConsoleChild(
        21612,
        "_auto_console_21612",
        6544,
        "_auto_console_21612",
        18748,
        false));
}

TEST(ConsoleWrapperCleanupTest, TerminatesStaleChildOwnedBySameWrapper) {
    EXPECT_TRUE(team_app::shouldTerminateWrapperConsoleChild(
        21612,
        "_auto_console_21612",
        6544,
        "_auto_console_21612",
        21612,
        true));
}
