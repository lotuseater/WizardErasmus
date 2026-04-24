#include "team_app/managed_terminal_semantics.h"

#include <gtest/gtest.h>

using nlohmann::json;

namespace team_app {
namespace {

TEST(ManagedTerminalSemanticsTest, BuildManagedTerminalByAgentIncludesDefaultEntryForMissingSidecar) {
    const json normalized =
        buildManagedTerminalByAgent(json::array(), {"erasmus", "worker-1"});

    ASSERT_TRUE(normalized.is_object());
    ASSERT_TRUE(normalized.contains("erasmus"));
    ASSERT_TRUE(normalized.contains("worker-1"));
    EXPECT_FALSE(normalized["erasmus"].value("present", true));
    EXPECT_FALSE(normalized["erasmus"].value("needs_recovery_attention", true));
    EXPECT_EQ(normalized["erasmus"].value("reason", std::string{"x"}), "");
    EXPECT_EQ(normalized["worker-1"].value("managed_session_id", std::string{"x"}), "");
}

TEST(ManagedTerminalSemanticsTest, BuildManagedTerminalByAgentCarriesSemanticStateAndAttention) {
    const json managed = json::array(
        {json{{"agent_id", "worker-1"},
              {"managed_session_id", "codex-4242"},
              {"provider", "codex"},
              {"semantic_state", "permissions_prompt"},
              {"state", "running"},
              {"last_text_source", "uia"},
              {"last_delivery_mode", "background_success"},
              {"last_no_focus_failure", "arrow_keys_ignored"}}});

    const json normalized = buildManagedTerminalByAgent(managed, {"worker-1"});

    ASSERT_TRUE(normalized.is_object());
    ASSERT_TRUE(normalized.contains("worker-1"));
    const json& entry = normalized["worker-1"];
    EXPECT_TRUE(entry.value("present", false));
    EXPECT_EQ(entry.value("managed_session_id", std::string{}), "codex-4242");
    EXPECT_EQ(entry.value("provider", std::string{}), "codex");
    EXPECT_EQ(entry.value("semantic_state", std::string{}), "permissions_prompt");
    EXPECT_EQ(entry.value("state", std::string{}), "running");
    EXPECT_EQ(entry.value("last_text_source", std::string{}), "uia");
    EXPECT_EQ(entry.value("last_delivery_mode", std::string{}), "background_success");
    EXPECT_EQ(entry.value("last_no_focus_failure", std::string{}), "arrow_keys_ignored");
    EXPECT_TRUE(entry.value("needs_recovery_attention", false));
    EXPECT_EQ(entry.value("reason", std::string{}), "waiting at Codex permissions prompt");
}

}  // namespace
}  // namespace team_app
