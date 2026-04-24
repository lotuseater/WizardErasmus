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
        {"selected_terminal_id", "erasmus"},
    };
    const json incoming = {
        {"phase", "planning"},
        {"selected_terminal_id", "worker-1"},
    };

    const json merged = mergeConsoleSnapshotForUi(incoming, previous);
    EXPECT_EQ(merged.value("task", std::string{}), "OpenMythos task");
    EXPECT_EQ(merged.value("session_title", std::string{}), "OpenMythos");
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

TEST(ConsoleSnapshotMergeTest, ReplacesKnownStateObjectsInsteadOfKeepingStaleKeys) {
    const json previous = {
        {"agent_status_by_agent", {{"erasmus", "working"}, {"fenrus", "reviewing"}}},
        {"agent_status_reason_by_agent",
         {{"erasmus", "awaiting response"},
          {"fenrus", "blocking review is in progress"}}},
        {"managed_terminal_by_agent",
         {{"erasmus", {{"present", true}, {"semantic_state", "plan_mode"}}},
          {"fenrus", {{"present", true}, {"semantic_state", "generic_question"}}}}},
        {"tree_children_by_agent", {{"erasmus", json::array({"fenrus", "worker-1"})}}},
        {"desired_launch_profile_by_agent",
         {{"fenrus", {{"preset", "codex"}}}, {"erasmus", {{"preset", "claude-code"}}}}},
        {"task", "carry forward stable metadata"},
    };
    const json incoming = {
        {"agent_status_by_agent", {{"erasmus", "awaiting_review"}}},
        {"agent_status_reason_by_agent",
         {{"erasmus", "waiting for blocking review"}}},
        {"managed_terminal_by_agent",
         {{"erasmus", {{"present", true}, {"semantic_state", "trust_prompt"}}}}},
        {"tree_children_by_agent", {{"erasmus", json::array({"worker-1"})}}},
        {"desired_launch_profile_by_agent", {{"erasmus", {{"preset", "claude-code"}}}}},
    };

    const json merged = mergeConsoleSnapshotForUi(incoming, previous);
    EXPECT_EQ(merged.value("task", std::string{}), "carry forward stable metadata");
    ASSERT_TRUE(merged["agent_status_by_agent"].is_object());
    EXPECT_EQ(merged["agent_status_by_agent"].size(), 1u);
    EXPECT_EQ(merged["agent_status_by_agent"].value("erasmus", std::string{}),
              "awaiting_review");
    EXPECT_FALSE(merged["agent_status_by_agent"].contains("fenrus"));
    ASSERT_TRUE(merged["managed_terminal_by_agent"].is_object());
    EXPECT_EQ(merged["managed_terminal_by_agent"].size(), 1u);
    EXPECT_EQ(merged["managed_terminal_by_agent"]["erasmus"].value("semantic_state", std::string{}),
              "trust_prompt");
    EXPECT_FALSE(merged["managed_terminal_by_agent"].contains("fenrus"));
    ASSERT_TRUE(merged["tree_children_by_agent"].is_object());
    EXPECT_EQ(merged["tree_children_by_agent"].size(), 1u);
    EXPECT_EQ(merged["tree_children_by_agent"]["erasmus"], json::array({"worker-1"}));
    ASSERT_TRUE(merged["desired_launch_profile_by_agent"].is_object());
    EXPECT_EQ(merged["desired_launch_profile_by_agent"].size(), 1u);
    EXPECT_FALSE(merged["desired_launch_profile_by_agent"].contains("fenrus"));
}

TEST(ConsoleSnapshotMergeTest, ReplacesSelectionAndInspectionStateInsteadOfKeepingOldValues) {
    const json previous = {
        {"selected_agent", "fenrus"},
        {"selected_terminal_id", "fenrus"},
        {"terminal_show_low_signal", true},
        {"inspection_state",
         {{"snapshot_stale", false}, {"last_snapshot_tick", 1200}, {"last_wait_reason", ""}}},
    };
    const json incoming = {
        {"selected_agent", "erasmus"},
        {"selected_terminal_id", "erasmus"},
        {"terminal_show_low_signal", false},
        {"inspection_state",
         {{"snapshot_stale", true}, {"last_snapshot_tick", 0}, {"last_wait_reason", "syncing"}}},
    };

    const json merged = mergeConsoleSnapshotForUi(incoming, previous);
    EXPECT_EQ(merged.value("selected_agent", std::string{}), "erasmus");
    EXPECT_EQ(merged.value("selected_terminal_id", std::string{}), "erasmus");
    EXPECT_FALSE(merged.value("terminal_show_low_signal", true));
    ASSERT_TRUE(merged["inspection_state"].is_object());
    EXPECT_TRUE(merged["inspection_state"].value("snapshot_stale", false));
    EXPECT_EQ(merged["inspection_state"].value("last_snapshot_tick", -1), 0);
    EXPECT_EQ(merged["inspection_state"].value("last_wait_reason", std::string{}),
              "syncing");
}

TEST(ConsoleSnapshotMergeTest,
     PreservesActiveSessionIdentityWhenIncomingSnapshotRegressesToIdleMetadata) {
    const json previous = {
        {"phase", "execution"},
        {"task", "Launch five workers and verify file churn"},
        {"session_title", "Real visual automation run"},
        {"session_id", "session-123"},
        {"project_path", "C:/repo/Wizard_Erasmus"},
        {"agent_status_by_agent",
         {{"erasmus", "supervising"}, {"worker-1", "working"}, {"worker-2", "working"}}},
        {"tree_agents",
         json::array({json{{"id", "erasmus"}}, json{{"id", "worker-1"}}, json{{"id", "worker-2"}}})},
    };
    const json incoming = {
        {"phase", "idle"},
        {"task", ""},
        {"session_title", ""},
        {"agent_status_by_agent",
         {{"erasmus", "supervising"}, {"worker-1", "working"}, {"worker-2", "working"}}},
        {"tree_agents",
         json::array({json{{"id", "erasmus"}}, json{{"id", "worker-1"}}, json{{"id", "worker-2"}}})},
    };

    const json merged = mergeConsoleSnapshotForUi(incoming, previous);
    EXPECT_EQ(merged.value("phase", std::string{}), "execution");
    EXPECT_EQ(merged.value("task", std::string{}),
              "Launch five workers and verify file churn");
    EXPECT_EQ(merged.value("session_title", std::string{}), "Real visual automation run");
    EXPECT_EQ(merged.value("session_id", std::string{}), "session-123");
    EXPECT_EQ(merged.value("project_path", std::string{}), "C:/repo/Wizard_Erasmus");
    ASSERT_TRUE(merged["agent_status_by_agent"].is_object());
    EXPECT_EQ(merged["agent_status_by_agent"].value("worker-1", std::string{}), "working");
}

}  // namespace
}  // namespace team_app
