#include "console_snapshot_merge.h"

#include <gtest/gtest.h>

using nlohmann::json;

namespace team_app {
namespace {

TEST(ConsoleSnapshotMergeTest, PreservesMissingUiFieldsFromPreviousSnapshot) {
    const json previous = {
        {"phase", "planning"},
        {"task", "OpenMythos task"},
        {"session_title", "OpenMythos"},
        {"tree_agents", json::array({json{{"id", "erasmus"}, {"status", "working"}}})},
        {"selected_terminal_id", "erasmus"},
    };
    const json incoming = {
        {"phase", "planning"},
        {"selected_terminal_id", "worker-1"},
    };

    const json merged = mergeConsoleSnapshotForUi(incoming, previous);
    EXPECT_EQ(merged.value("task", std::string{}), "OpenMythos task");
    EXPECT_EQ(merged.value("session_title", std::string{}), "OpenMythos");
    ASSERT_TRUE(merged.contains("tree_agents"));
    ASSERT_TRUE(merged["tree_agents"].is_array());
    ASSERT_EQ(merged["tree_agents"].size(), 1u);
    EXPECT_EQ(merged.value("selected_terminal_id", std::string{}), "worker-1");
}

TEST(ConsoleSnapshotMergeTest, AllowsExplicitEmptyValuesToReplacePreviousOnes) {
    const json previous = {
        {"project_summary", "old summary"},
        {"tree_agents", json::array({json{{"id", "erasmus"}}})},
    };
    const json incoming = {
        {"project_summary", ""},
        {"tree_agents", json::array()},
    };

    const json merged = mergeConsoleSnapshotForUi(incoming, previous);
    EXPECT_EQ(merged.value("project_summary", std::string{"fallback"}), "");
    ASSERT_TRUE(merged.contains("tree_agents"));
    ASSERT_TRUE(merged["tree_agents"].is_array());
    EXPECT_TRUE(merged["tree_agents"].empty());
}

}  // namespace
}  // namespace team_app
